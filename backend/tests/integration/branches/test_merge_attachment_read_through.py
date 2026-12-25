"""Readers of entity attachments follow merges and keep the stored row where it was.

A merge is a revision membership: the merged-away entity stays and what people
attached to it (comments, notes, tags, custom fields, glossary terms, avatars,
pins, bookmarks, subscriptions) stays stored under its id. Readers of the
survivor show it, unless the duplicate carries a record requirement the open
survivor does not share.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.assets.avatars import AVATAR_SOURCE_UPLOAD, AssetAvatar
from backend.models.assets.comments import AssetComment
from backend.models.assets.custom_fields import AssetCustomFieldValue
from backend.models.assets.notes import AssetNote
from backend.models.assets.tags import AssetTag
from backend.models.knowledge.entities import Entity
from backend.models.projects.asset_pins import ProjectAssetPin
from backend.models.projects.projects import Project
from backend.modules.assets.avatars import load_avatar_map
from backend.modules.assets.workspace_enrichment import load_note_map, load_tag_map
from backend.modules.assets.workspace_pinned_listing import list_pinned_project_assets
from backend.modules.bookmarks.service import (
    bookmark_asset,
    bookmark_statuses_for_refs,
    is_bookmarked,
    list_user_bookmarks,
    unbookmark_asset,
)
from backend.modules.comments.service import (
    count_comments_by_asset,
    list_asset_comments,
    post_comment,
)
from backend.modules.glossary import attach_term, create_term, terms_for_asset
from backend.modules.glossary.usage import assets_for_term_hydrated
from backend.modules.library.views import _starred_on_survivors
from backend.modules.notifications.subscriptions import (
    create_subscription,
    list_subscriptions_for_event,
)
from backend.tests.integration.branches.test_logical_merge_facts import _merge, _person
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.support.guest_access import (
    define_dimension,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration

ENTITY = "entity"

# Open duplicates fold onto the keeper; a restricted duplicate must not.
OPEN_AND_RESTRICTED = pytest.mark.parametrize(
    "restricted", [False, True], ids=["open", "restricted"]
)


class _Pair:
    """A keeper and a duplicate; the duplicate is merged in by ``merge``."""

    def __init__(self, session: Session, project: Project, *, restricted: bool) -> None:
        self.session = session
        self.project = project
        self.restricted = restricted
        self.keeper = _person(session, project, "Keeper")
        self.duplicate = _person(session, project, "Duplicate")
        self.keeper_id = self.keeper.id
        self.duplicate_id = self.duplicate.id

    def merge(self) -> None:
        if self.restricted:
            keys = define_dimension(self.session, self.project, "attach_access", ["staff"])
            restrict_entity(self.session, keys, self.duplicate_id, "staff")
        # Ids only: a restricted duplicate is read as the owner, an open one as the caller.
        keeper = SimpleNamespace(id=self.keeper_id)
        duplicate = SimpleNamespace(id=self.duplicate_id)
        if self.restricted:
            with owner_role(self.session):
                _merge(self.session, self.project, keeper, duplicate)  # type: ignore[arg-type]
        else:
            _merge(self.session, self.project, keeper, duplicate)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _acting_as_the_admin(project: Project, admin_user: User):
    """Reads and writes run in the project's tenant as a principal with no key grants."""
    with _as(project, admin_user):
        yield


@pytest.fixture
def make_pair(db_session: Session, project: Project):
    def _make(restricted: bool) -> _Pair:
        return _Pair(db_session, project, restricted=restricted)

    return _make


@OPEN_AND_RESTRICTED
def test_comments_on_the_duplicate_join_the_keepers_thread(
    db_session: Session, admin_user: User, make_pair, restricted: bool
) -> None:
    pair = make_pair(restricted)
    on_keeper = post_comment(
        db_session, author_id=admin_user.id, asset_kind=ENTITY, asset_id=pair.keeper_id, body="k"
    )
    on_duplicate = post_comment(
        db_session, author_id=admin_user.id, asset_kind=ENTITY, asset_id=pair.duplicate_id, body="d"
    )
    keeper_comment_id, duplicate_comment_id = on_keeper.id, on_duplicate.id
    project_id = pair.project.id
    pair.merge()

    thread = list_asset_comments(db_session, asset_kind=ENTITY, asset_id=pair.keeper_id)
    expected = [keeper_comment_id] if restricted else [keeper_comment_id, duplicate_comment_id]
    assert sorted(row.id for row in thread) == sorted(expected)

    counts = {
        asset_id: count
        for kind, asset_id, count in count_comments_by_asset(
            db_session, project_id=project_id, tenant_id=pair.project.tenant_id
        )
        if kind == ENTITY
    }
    if restricted:
        assert counts == {pair.keeper_id: 1}
    else:
        assert counts == {pair.keeper_id: 2}
    with owner_role(db_session):
        stored = db_session.get(AssetComment, duplicate_comment_id)
        assert stored is not None and stored.asset_id == pair.duplicate_id


def test_comments_on_other_kinds_are_not_expanded(db_session: Session, admin_user: User) -> None:
    """A comment list for a non-entity kind matches only the id it was asked for."""
    asset_id = uuid.uuid4()
    assert list_asset_comments(db_session, asset_kind="document", asset_id=asset_id) == []


@OPEN_AND_RESTRICTED
def test_notes_show_through_when_the_keeper_has_none(
    db_session: Session, project: Project, admin_client: TestClient, make_pair, restricted: bool
) -> None:
    from backend.api.notes import _read_note
    from backend.modules.assets import AssetKind

    pair = make_pair(restricted)
    note = AssetNote(
        project_id=project.id, asset_kind=ENTITY, asset_id=pair.duplicate_id, body="from dup"
    )
    db_session.add(note)
    db_session.flush()
    note_id = note.id
    pair.merge()

    found = _read_note(db_session, project.id, AssetKind.ENTITY, pair.keeper_id)
    assert (found.id if found else None) == (None if restricted else note_id)
    assert load_note_map(db_session, project.id, [(ENTITY, pair.keeper_id)]) == (
        {} if restricted else {(ENTITY, pair.keeper_id): "from dup"}
    )
    with owner_role(db_session):
        assert db_session.get(AssetNote, note_id).asset_id == pair.duplicate_id


def test_the_keepers_own_note_wins_over_a_duplicates(
    db_session: Session, project: Project, make_pair
) -> None:
    from backend.api.notes import _read_note
    from backend.modules.assets import AssetKind

    pair = make_pair(False)
    for entity_id, body in ((pair.duplicate_id, "dup note"), (pair.keeper_id, "own note")):
        db_session.add(
            AssetNote(project_id=project.id, asset_kind=ENTITY, asset_id=entity_id, body=body)
        )
    db_session.flush()
    pair.merge()

    found = _read_note(db_session, project.id, AssetKind.ENTITY, pair.keeper_id)
    assert found is not None and found.body == "own note"
    assert load_note_map(db_session, project.id, [(ENTITY, pair.keeper_id)]) == {
        (ENTITY, pair.keeper_id): "own note"
    }


@OPEN_AND_RESTRICTED
def test_tags_show_through_once_per_label(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
    make_pair,
    restricted: bool,
) -> None:
    pair = make_pair(restricted)
    for entity_id, label in (
        (pair.keeper_id, "shared"),
        (pair.duplicate_id, "shared"),
        (pair.duplicate_id, "dup-only"),
    ):
        db_session.add(
            AssetTag(project_id=project.id, asset_kind=ENTITY, asset_id=entity_id, label=label)
        )
    db_session.commit()
    pair.merge()
    db_session.commit()

    listed = admin_client.get(
        f"/api/projects/{project.id}/tags",
        params={"asset_kind": ENTITY, "asset_id": str(pair.keeper_id)},
    )
    assert listed.status_code == 200, listed.text
    labels = [row["label"] for row in listed.json()]
    assert labels == (["shared"] if restricted else ["dup-only", "shared"])
    tag_map = load_tag_map(db_session, project.id, [(ENTITY, pair.keeper_id)])
    assert [tag.label for tag in tag_map.get((ENTITY, pair.keeper_id), [])] == labels

    counts = admin_client.get(f"/api/projects/{project.id}/tags/labels/counts")
    assert counts.status_code == 200, counts.text
    by_label = {row["label"]: row["count"] for row in counts.json()}
    # The open duplicate is the keeper's one asset. The restricted one is hidden from
    # this caller and never folded into the keeper's count.
    assert by_label == ({"shared": 1} if restricted else {"shared": 1, "dup-only": 1})
    with owner_role(db_session):
        stored = db_session.scalars(
            select(AssetTag).where(col(AssetTag.asset_id) == pair.duplicate_id)
        ).all()
        assert sorted(tag.label for tag in stored) == ["dup-only", "shared"]


@OPEN_AND_RESTRICTED
def test_custom_field_values_fill_gaps_and_the_keepers_own_wins(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
    make_pair,
    restricted: bool,
) -> None:
    for name in ("title", "nickname"):
        created = admin_client.post(
            "/api/admin/asset-custom-fields",
            json={"asset_kind": ENTITY, "field_name": name, "field_type": "text"},
        )
        assert created.status_code in (201, 409), created.text
    pair = make_pair(restricted)
    for entity_id, name, value in (
        (pair.keeper_id, "title", "Keeper title"),
        (pair.duplicate_id, "title", "Duplicate title"),
        (pair.duplicate_id, "nickname", "Ace"),
    ):
        db_session.add(
            AssetCustomFieldValue(
                project_id=project.id,
                asset_kind=ENTITY,
                asset_id=entity_id,
                field_name=name,
                value=value,
            )
        )
    db_session.commit()
    pair.merge()
    db_session.commit()

    bundle = admin_client.get(
        f"/api/projects/{project.id}/custom-fields",
        params={"asset_kind": ENTITY, "asset_id": str(pair.keeper_id)},
    )
    assert bundle.status_code == 200, bundle.text
    values = {row["field_name"]: row["value"] for row in bundle.json()["values"]}
    assert values == (
        {"title": "Keeper title"} if restricted else {"title": "Keeper title", "nickname": "Ace"}
    )
    with owner_role(db_session):
        stored = db_session.scalars(
            select(AssetCustomFieldValue).where(
                col(AssetCustomFieldValue.asset_id) == pair.duplicate_id
            )
        ).all()
        assert {row.field_name: row.value for row in stored} == {
            "title": "Duplicate title",
            "nickname": "Ace",
        }


@OPEN_AND_RESTRICTED
def test_glossary_terms_on_the_duplicate_show_on_the_keeper(
    db_session: Session, project: Project, make_pair, restricted: bool
) -> None:
    from backend.modules.assets import AssetKind

    pair = make_pair(restricted)
    term = create_term(db_session, term="Starter", tenant_id=project.tenant_id)
    both = create_term(db_session, term="Both", tenant_id=project.tenant_id)
    db_session.flush()
    attach_term(
        db_session, asset_kind=AssetKind.ENTITY, asset_id=pair.duplicate_id, term_id=term.id
    )
    attach_term(
        db_session, asset_kind=AssetKind.ENTITY, asset_id=pair.duplicate_id, term_id=both.id
    )
    attach_term(db_session, asset_kind=AssetKind.ENTITY, asset_id=pair.keeper_id, term_id=both.id)
    term_id = term.id
    pair.merge()

    shown = terms_for_asset(
        db_session,
        asset_kind=AssetKind.ENTITY,
        asset_id=pair.keeper_id,
        tenant_id=project.tenant_id,
    )
    assert sorted(t.term for t in shown) == (["Both"] if restricted else ["Both", "Starter"])

    usage = assets_for_term_hydrated(db_session, term_id, tenant_id=project.tenant_id)
    assert [row["asset_id"] for row in usage] == [
        pair.duplicate_id if restricted else pair.keeper_id
    ]


@OPEN_AND_RESTRICTED
def test_avatars_borrow_from_the_duplicate_only_when_the_keeper_has_none(
    db_session: Session, project: Project, make_pair, restricted: bool
) -> None:
    pair = make_pair(restricted)
    db_session.add(
        AssetAvatar(
            tenant_id=project.tenant_id,
            project_id=project.id,
            asset_kind=ENTITY,
            asset_id=pair.duplicate_id,
            object_key="k/dup",
            content_type="image/png",
            size_bytes=1,
            source=AVATAR_SOURCE_UPLOAD,
        )
    )
    db_session.flush()
    pair.merge()

    refs = [(ENTITY, pair.keeper_id)]
    mapped = load_avatar_map(db_session, refs, tenant_id=project.tenant_id)
    if restricted:
        assert mapped == {}
    else:
        assert mapped == {
            (ENTITY, pair.keeper_id): f"/api/assets/entity/{pair.duplicate_id}/avatar"
        }

    db_session.add(
        AssetAvatar(
            tenant_id=project.tenant_id,
            project_id=project.id,
            asset_kind=ENTITY,
            asset_id=pair.keeper_id,
            object_key="k/keeper",
            content_type="image/png",
            size_bytes=1,
            source=AVATAR_SOURCE_UPLOAD,
        )
    )
    db_session.flush()
    own = load_avatar_map(db_session, refs, tenant_id=project.tenant_id)
    assert own == {(ENTITY, pair.keeper_id): f"/api/assets/entity/{pair.keeper_id}/avatar"}


@OPEN_AND_RESTRICTED
def test_pins_on_the_duplicate_present_the_keeper_once(
    db_session: Session, project: Project, admin_client: TestClient, make_pair, restricted: bool
) -> None:
    pair = make_pair(restricted)
    for order, entity_id in enumerate((pair.duplicate_id, pair.keeper_id)):
        db_session.add(
            ProjectAssetPin(
                project_id=project.id,
                tenant_id=project.tenant_id,
                asset_kind=ENTITY,
                asset_id=entity_id,
                sort_order=order,
            )
        )
    db_session.commit()
    pair.merge()
    db_session.commit()

    listed = admin_client.get(f"/api/projects/{project.id}/pins")
    assert listed.status_code == 200, listed.text
    shown = [row["asset_id"] for row in listed.json()]
    assert shown == [str(pair.keeper_id)]

    pinned = list_pinned_project_assets(db_session, project.id)
    assert [descriptor.id for descriptor in pinned if descriptor.id == pair.duplicate_id] == []
    assert pair.keeper_id in [descriptor.id for descriptor in pinned]

    if not restricted:
        # The survivor's id reaches the survivor's own pin; the duplicate's stays stored.
        removed = admin_client.delete(f"/api/projects/{project.id}/pins/entity/{pair.keeper_id}")
        assert removed.status_code == 204
    with owner_role(db_session):
        stored = db_session.scalars(
            select(ProjectAssetPin).where(col(ProjectAssetPin.asset_id) == pair.duplicate_id)
        ).all()
        assert len(stored) == 1


def test_a_pin_held_only_by_the_duplicate_lists_and_unpins_through_the_keeper(
    db_session: Session, project: Project, admin_client: TestClient, make_pair
) -> None:
    pair = make_pair(False)
    db_session.add(
        ProjectAssetPin(
            project_id=project.id,
            tenant_id=project.tenant_id,
            asset_kind=ENTITY,
            asset_id=pair.duplicate_id,
            sort_order=0,
        )
    )
    db_session.commit()
    pair.merge()
    db_session.commit()

    listed = admin_client.get(f"/api/projects/{project.id}/pins")
    assert [row["asset_id"] for row in listed.json()] == [str(pair.keeper_id)]
    pinned = list_pinned_project_assets(db_session, project.id)
    assert [descriptor.id for descriptor in pinned] == [pair.keeper_id]

    removed = admin_client.delete(f"/api/projects/{project.id}/pins/entity/{pair.keeper_id}")
    assert removed.status_code == 204
    assert admin_client.get(f"/api/projects/{project.id}/pins").json() == []


@OPEN_AND_RESTRICTED
def test_bookmarks_on_the_duplicate_star_the_keeper(
    db_session: Session, admin_user: User, project: Project, make_pair, restricted: bool
) -> None:
    pair = make_pair(restricted)
    bookmark_asset(db_session, user_id=admin_user.id, asset_kind=ENTITY, asset_id=pair.duplicate_id)
    pair.merge()
    keeper_ref = (ENTITY, pair.keeper_id)

    assert is_bookmarked(
        db_session, user_id=admin_user.id, asset_kind=ENTITY, asset_id=pair.keeper_id
    ) is (not restricted)
    statuses = bookmark_statuses_for_refs(db_session, user_id=admin_user.id, refs=[keeper_ref])
    assert statuses == {keeper_ref: not restricted}

    listed = list_user_bookmarks(db_session, user_id=admin_user.id, asset_kind=ENTITY)
    # An unprivileged reader does not see the restricted duplicate's bookmark at all.
    assert [row.asset_id for row in listed] == ([] if restricted else [pair.keeper_id])

    with owner_role(db_session):
        starred = _starred_on_survivors(
            db_session,
            project.id,
            [(datetime.now(timezone.utc), "asset", ENTITY, pair.duplicate_id)],
        )
    assert [entry[3] for entry in starred] == [pair.duplicate_id if restricted else pair.keeper_id]

    # The stored bookmark still names the duplicate, and the keeper's star clears it.
    with owner_role(db_session):
        stored = db_session.execute(
            text("SELECT asset_id FROM user_asset_bookmarks WHERE user_id = :u"),
            {"u": admin_user.id},
        ).all()
        assert [row.asset_id for row in stored] == [pair.duplicate_id]
    if not restricted:
        assert unbookmark_asset(
            db_session, user_id=admin_user.id, asset_kind=ENTITY, asset_id=pair.keeper_id
        )


def test_a_bookmark_on_both_lists_the_keeper_once(
    db_session: Session, admin_user: User, project: Project, make_pair
) -> None:
    pair = make_pair(False)
    for entity_id in (pair.duplicate_id, pair.keeper_id):
        bookmark_asset(db_session, user_id=admin_user.id, asset_kind=ENTITY, asset_id=entity_id)
    pair.merge()

    listed = list_user_bookmarks(db_session, user_id=admin_user.id)
    assert [row.asset_id for row in listed] == [pair.keeper_id]


@OPEN_AND_RESTRICTED
def test_subscriptions_on_the_duplicate_fire_for_the_keeper(
    db_session: Session, admin_user: User, project: Project, make_pair, restricted: bool
) -> None:
    pair = make_pair(restricted)
    subscription = create_subscription(
        db_session,
        user_id=admin_user.id,
        project_id=project.id,
        delivery="in_app",
        asset_kind=ENTITY,
        asset_id=pair.duplicate_id,
        tenant_id=project.tenant_id,
    )
    subscription_id = subscription.id
    pair.merge()

    fired = list_subscriptions_for_event(
        db_session,
        project_id=project.id,
        verb="entity.updated",
        asset_kind=ENTITY,
        asset_id=pair.keeper_id,
    )
    assert [row.id for row in fired] == ([] if restricted else [subscription_id])
    own = list_subscriptions_for_event(
        db_session,
        project_id=project.id,
        verb="entity.updated",
        asset_kind=ENTITY,
        asset_id=pair.duplicate_id,
    )
    assert [row.id for row in own] == [subscription_id]
    with owner_role(db_session):
        assert db_session.get(Entity, pair.duplicate_id) is not None


def _tag(session: Session, project: Project, entity_id: uuid.UUID, label: str) -> None:
    session.add(AssetTag(project_id=project.id, asset_kind=ENTITY, asset_id=entity_id, label=label))


def test_removing_a_label_through_the_keeper_removes_it_from_the_duplicate(
    db_session: Session, project: Project, admin_client: TestClient, make_pair
) -> None:
    pair = make_pair(False)
    _tag(db_session, project, pair.keeper_id, "shared")
    _tag(db_session, project, pair.duplicate_id, "shared")
    db_session.commit()
    pair.merge()
    db_session.commit()

    removed = admin_client.delete(
        f"/api/projects/{project.id}/tags",
        params={"asset_kind": ENTITY, "asset_id": str(pair.keeper_id), "label": "shared"},
    )
    assert removed.status_code == 204, removed.text
    with owner_role(db_session):
        assert (
            db_session.scalars(select(AssetTag).where(col(AssetTag.label) == "shared")).all() == []
        )


def test_a_duplicates_editor_restriction_still_guards_its_labels(
    db_session: Session, project: Project, admin_client: TestClient, make_pair
) -> None:
    pair = make_pair(False)
    _tag(db_session, project, pair.duplicate_id, "guarded")
    db_session.commit()
    keys = define_dimension(db_session, project, "attach_editors", ["staff"])
    restrict_operation(db_session, keys, ENTITY, pair.duplicate_id, "write", "staff")
    pair.merge()
    db_session.commit()

    refused = admin_client.delete(
        f"/api/projects/{project.id}/tags",
        params={"asset_kind": ENTITY, "asset_id": str(pair.keeper_id), "label": "guarded"},
    )
    assert refused.status_code == 403, refused.text
    with owner_role(db_session):
        assert [tag.asset_id for tag in db_session.scalars(select(AssetTag)).all()] == [
            pair.duplicate_id
        ]


def test_deleting_the_keepers_note_leaves_the_duplicates_note(
    db_session: Session, project: Project, admin_client: TestClient, make_pair
) -> None:
    pair = make_pair(False)
    for entity_id, body in ((pair.duplicate_id, "dup note"), (pair.keeper_id, "own note")):
        db_session.add(
            AssetNote(project_id=project.id, asset_kind=ENTITY, asset_id=entity_id, body=body)
        )
    db_session.commit()
    pair.merge()
    db_session.commit()

    deleted = admin_client.delete(
        f"/api/projects/{project.id}/notes",
        params={"asset_kind": ENTITY, "asset_id": str(pair.keeper_id)},
    )
    assert deleted.status_code == 204, deleted.text
    with owner_role(db_session):
        remaining = db_session.scalars(select(AssetNote)).all()
        assert [(note.asset_id, note.body) for note in remaining] == [
            (pair.duplicate_id, "dup note")
        ]
