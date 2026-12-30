"""Hosted-app reads are cached per viewer and served only at their exact inputs' version.

Covers what the cache must never do: share an entry between viewers whose
access differs, serve a read after the viewer lost access to part of it, or
serve a record's old value after a write. And what it is for: a repeat read is
served without recomputation, every table a cached read touches is journaled,
and the warmer recomputes a viewer's reads after a change.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator

import pytest
from prometheus_client import REGISTRY
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from backend.api.public_apps import viewer_read_cache, viewer_read_specs, viewer_read_warm
from backend.api.public_apps.viewer_read_warm import WARMED, warm_publication
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.app_publication_sources import (
    SOURCE_APPROVED,
    SOURCE_REVOKED,
    PublicationSourceProject,
)
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.modules.ontology.read_cache.fence import read_fence
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.members import add_member
from backend.tests.api.access.test_public_app_organization_access import (
    _credential,
    _member,
    _organization_app,
)
from backend.tests.api.operations.test_public_app_operational_runtime import _task
from backend.tests.api.operations.test_public_app_operational_runtime import (
    operational_project as operational_project,
)
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    owner_role,
    restrict_entity,
)
from backend.tests.support.read_cache import commit_boundary, public_app_commit_boundary

pytestmark = pytest.mark.integration

RUNTIME = "public_app_operational_runtime"
PAGE = "public_app_page_entities"
RELATIONSHIPS = "public_app_list_relationships"

#: Tables a request reads outside the cached computation, re-read on every request:
#: the viewer's credential, the record of which types the app reads, and the
#: shared response cache's own version probe.
_PER_REQUEST_TABLES = frozenset(
    {
        "public.public_app_viewer_sessions",
        "public.public_app_type_reads",
        "public.read_cache_changes",
    }
)
_RELATION = re.compile(r"\b(?:FROM|JOIN)\s+([a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)?)", re.I)


def _count(read: str, outcome: str) -> float:
    value = REGISTRY.get_sample_value(
        "lodge_public_app_read_cache_total", {"read": read, "outcome": outcome}
    )
    return value or 0.0


class _App:
    """The hosted app as a visitor reaches it.

    Each request reads what the test wrote before it as committed by an earlier
    transaction, the position of a real request (``public_app_commit_boundary``).
    """

    def __init__(self, session: Session, visitor, link: str, publication_id: uuid.UUID) -> None:
        self.session = session
        self.visitor = visitor
        self.link = link
        self.publication_id = publication_id

    def get(self, path: str, headers: dict[str, str] | None = None, **params):
        public_app_commit_boundary(self.session)
        response = self.visitor.get(
            f"/api/public-apps/{self.link}/ontology/{path}", params=params, headers=headers or {}
        )
        assert response.status_code == 200, response.text
        return response

    def runtime(self, headers: dict[str, str] | None = None) -> set[str]:
        body = self.get("operational-runtime", headers, entity_type="review_task", limit=500)
        return {row["canonical_name"] for row in body.json()["objects"]}

    def page(self, headers: dict[str, str] | None = None) -> set[str]:
        body = self.get("entities/page", headers, entity_type="review_task", limit=200)
        return {row["canonical_name"] for row in body.json()["items"]}


@pytest.fixture
def hosted(publisher, visitor, db_session: Session, operational_project: Project) -> _App:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _organization_app(publisher, operational_project, mode="link")
    publication = db_session.exec(
        select(PublicAppPublication).where(
            PublicAppPublication.app_workspace_id == uuid.UUID(workspace["id"])
        )
    ).one()
    return _App(db_session, visitor, link, publication.id)


@pytest.fixture
def staff(db_session: Session, operational_project: Project) -> AthleteKeys:
    """An open task, and one only holders of the ``staff`` key may read."""
    _task(db_session, operational_project, "Open task")
    private = _task(db_session, operational_project, "Staff task")
    defined = define_dimension(db_session, operational_project, "read_scope", ["staff"])
    restrict_entity(db_session, defined, private.id, "staff")
    return defined


def _editor(db_session: Session, project: Project) -> User:
    user = _member(db_session)
    add_member(db_session, project_id=project.id, user_id=user.id, role="editor")
    db_session.commit()
    return user


def _grant(db_session: Session, project: Project, user: User, keys: list[uuid.UUID]) -> None:
    with owner_role(db_session):
        replace_principal_grants(
            db_session,
            project.id,
            AccessPrincipal("user", str(user.id)),
            source_kind="direct",
            source_id=uuid.UUID(int=user.id.int ^ 1),
            key_ids=keys,
        )
    db_session.commit()


def _headers(publisher, user: User, hosted: _App) -> dict[str, str]:
    return _credential(publisher, user, hosted.link, host="testserver")


def test_viewers_with_different_grants_never_share_entries(
    publisher, hosted: _App, db_session: Session, operational_project: Project, staff: AthleteKeys
) -> None:
    cleared = _editor(db_session, operational_project)
    uncleared = _editor(db_session, operational_project)
    _grant(db_session, operational_project, cleared, [staff.keys["staff"]])
    as_cleared = _headers(publisher, cleared, hosted)
    as_uncleared = _headers(publisher, uncleared, hosted)
    hits = _count(RUNTIME, "hit")

    first = [hosted.runtime(as_cleared), hosted.runtime(as_uncleared), hosted.runtime()]
    again = [hosted.runtime(as_cleared), hosted.runtime(as_uncleared), hosted.runtime()]

    expected = [{"Open task", "Staff task"}, {"Open task"}, {"Open task"}]
    assert first == expected
    assert again == expected
    assert _count(RUNTIME, "hit") - hits == 3


def test_revoking_a_grant_takes_effect_on_the_next_read(
    publisher, hosted: _App, db_session: Session, operational_project: Project, staff: AthleteKeys
) -> None:
    viewer = _editor(db_session, operational_project)
    _grant(db_session, operational_project, viewer, [staff.keys["staff"]])
    headers = _headers(publisher, viewer, hosted)
    assert hosted.page(headers) == {"Open task", "Staff task"}
    assert hosted.page(headers) == {"Open task", "Staff task"}

    _grant(db_session, operational_project, viewer, [])

    assert hosted.page(headers) == {"Open task"}
    assert hosted.runtime(headers) == {"Open task"}


def test_a_record_change_is_served_on_the_next_read(
    publisher, hosted: _App, db_session: Session, operational_project: Project
) -> None:
    task = _task(db_session, operational_project, "Draft task")
    headers = _headers(publisher, _editor(db_session, operational_project), hosted)
    assert hosted.page(headers) == {"Draft task"}
    assert hosted.page(headers) == {"Draft task"}

    task.canonical_name = "Final task"
    db_session.add(task)
    db_session.commit()

    assert hosted.page(headers) == {"Final task"}


def test_a_repeat_read_is_served_from_the_cache_with_its_validator(
    publisher, hosted: _App, db_session: Session, operational_project: Project
) -> None:
    _task(db_session, operational_project, "Cached task")
    headers = _headers(publisher, _editor(db_session, operational_project), hosted)
    computed = hosted.get("entities/page", headers, entity_type="review_task", limit=200)
    hits = _count(PAGE, "hit")

    stored = hosted.get("entities/page", headers, entity_type="review_task", limit=200)
    public_app_commit_boundary(db_session)
    revalidated = hosted.visitor.get(
        f"/api/public-apps/{hosted.link}/ontology/entities/page",
        params={"entity_type": "review_task", "limit": 200},
        headers={**headers, "If-None-Match": computed.headers["etag"]},
    )

    assert stored.json() == computed.json()
    assert 'pubread;desc="miss"' in computed.headers["server-timing"]
    assert 'pubread;desc="hit"' in stored.headers["server-timing"]
    assert stored.headers["etag"].strip('"').removesuffix("-gz") == computed.headers["etag"].strip(
        '"'
    )
    assert stored.headers["cache-control"] == "private, no-cache"
    assert revalidated.status_code == 304
    assert _count(PAGE, "hit") - hits == 2


def test_a_project_with_irb_metadata_is_computed_every_time(
    publisher, hosted: _App, db_session: Session, operational_project: Project
) -> None:
    _task(db_session, operational_project, "Protocol task")
    db_session.execute(
        text('UPDATE projects SET irb_metadata = \'{"protocol": "P-1"}\' WHERE id = :id'),
        {"id": operational_project.id},
    )
    db_session.commit()
    headers = _headers(publisher, _editor(db_session, operational_project), hosted)
    uncacheable = _count(PAGE, "uncacheable")

    hosted.page(headers)
    hosted.page(headers)

    assert _count(PAGE, "uncacheable") - uncacheable == 2


@pytest.fixture
def statements() -> Iterator[list[str]]:
    captured: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany) -> None:
        captured.append(statement)

    event.listen(Engine, "before_cursor_execute", capture)
    try:
        yield captured
    finally:
        event.remove(Engine, "before_cursor_execute", capture)


def _relations(session: Session, statements: list[str]) -> set[str]:
    """The tables and views ``statements`` name, schema-qualified."""
    names = {match.lower() for statement in statements for match in _RELATION.findall(statement)}
    found = session.execute(
        text(
            "SELECT DISTINCT n.nspname || '.' || c.relname FROM unnest(CAST(:names AS text[])) name"
            " JOIN pg_class c ON c.oid = to_regclass(name)"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')"
        ),
        {"names": sorted(names)},
    )
    return set(found.scalars())


def test_every_table_a_cached_read_touches_is_journaled(
    publisher,
    hosted: _App,
    db_session: Session,
    operational_project: Project,
    staff: AthleteKeys,
    statements: list[str],
) -> None:
    with owner_role(db_session):
        open_task, staff_task = db_session.exec(
            select(Entity)
            .where(Entity.project_id == operational_project.id)
            .order_by(Entity.canonical_name)
        ).all()
        db_session.add(
            EntityRelationship(
                tenant_id=operational_project.tenant_id,
                project_id=operational_project.id,
                from_entity_id=open_task.id,
                to_entity_id=staff_task.id,
                relationship_type="blocks",
            )
        )
        db_session.flush()
    db_session.commit()
    viewer = _editor(db_session, operational_project)
    _grant(db_session, operational_project, viewer, [staff.keys["staff"]])
    headers = _headers(publisher, viewer, hosted)
    statements.clear()

    hosted.runtime(headers)
    hosted.page(headers)
    hosted.get("relationships", headers, relationship_type="blocks", limit=201)
    hosted.get("entities/page", headers, entity_type="review_task", search="task", view="full")

    touched = _relations(db_session, statements)
    assert {"public.entities", "public.entity_relationships"} <= touched
    assert touched - set(viewer_read_cache.READ_INPUTS) - _PER_REQUEST_TABLES == set()
    assert viewer_read_cache.journal_ready(db_session)


@pytest.fixture
def supplier(db_session: Session, operational_project: Project) -> Entity:
    """A record of another project, which a task of the app's own project links to."""
    task = _task(db_session, operational_project, "Open task")
    with owner_role(db_session):
        other = Project(
            tenant_id=operational_project.tenant_id,
            owner_id=operational_project.owner_id,
            name="Suppliers",
        )
        db_session.add(other)
        db_session.flush()
        record = Entity(
            tenant_id=other.tenant_id,
            project_id=other.id,
            entity_type="supplier",
            canonical_name="First name",
        )
        db_session.add(record)
        db_session.flush()
        db_session.add(
            EntityRelationship(
                tenant_id=operational_project.tenant_id,
                project_id=operational_project.id,
                from_entity_id=task.id,
                to_entity_id=record.id,
                relationship_type="supplied_by",
            )
        )
        db_session.flush()
    db_session.commit()
    return record


def test_a_linked_projects_reads_are_cached_and_follow_the_other_project(
    publisher,
    hosted: _App,
    db_session: Session,
    operational_project: Project,
    supplier: Entity,
    statements: list[str],
) -> None:
    viewer = _editor(db_session, operational_project)
    add_member(db_session, project_id=supplier.project_id, user_id=viewer.id, role="editor")
    # An app reads another project only while that project's owner approves it.
    approval = PublicationSourceProject(
        tenant_id=supplier.tenant_id,
        publication_id=hosted.publication_id,
        source_project_id=supplier.project_id,
        status=SOURCE_APPROVED,
        added_by=operational_project.owner_id,
        approved_by=operational_project.owner_id,
        approved_at=utcnow(),
    )
    db_session.add(approval)
    db_session.commit()
    headers = _headers(publisher, viewer, hosted)
    start = {
        (read, outcome): _count(read, outcome)
        for read in (RUNTIME, PAGE, RELATIONSHIPS)
        for outcome in ("hit", "uncacheable")
    }

    def links() -> list[dict]:
        body = hosted.get("relationships", headers, relationship_type="supplied_by", limit=201)
        return body.json()

    def counted(read: str, outcome: str) -> float:
        return _count(read, outcome) - start[(read, outcome)]

    statements.clear()
    for _ in range(2):
        hosted.runtime(headers)
        hosted.page(headers)
        shown = links()
    touched = _relations(db_session, statements)

    assert [link["to_entity_id"] for link in shown] == [str(supplier.id)]
    # A linked project was once never cached, so its apps recomputed every read.
    assert [counted(read, "hit") for read in (RUNTIME, PAGE, RELATIONSHIPS)] == [1, 1, 1]
    assert [counted(read, "uncacheable") for read in (RUNTIME, PAGE, RELATIONSHIPS)] == [0, 0, 0]
    assert touched - set(viewer_read_cache.READ_INPUTS) - _PER_REQUEST_TABLES == set()

    with owner_role(db_session):
        supplier.archived_at = utcnow()
        db_session.add(supplier)
    db_session.commit()
    assert links() == []

    with owner_role(db_session):
        supplier.archived_at = None
        db_session.add(supplier)
    db_session.commit()
    assert len(links()) == 1
    approval.status, approval.revoked_at = SOURCE_REVOKED, utcnow()
    approval.approved_by = approval.approved_at = None
    db_session.add(approval)
    db_session.commit()
    assert links() == []


def test_warming_recomputes_a_viewers_reads_after_a_change(
    publisher, hosted: _App, db_session: Session, operational_project: Project, monkeypatch
) -> None:
    # The warmer yields to a loaded host; this machine's load is not under test.
    monkeypatch.setattr(viewer_read_warm, "host_busy", lambda session: False)
    task = _task(db_session, operational_project, "Queued task")
    headers = _headers(publisher, _editor(db_session, operational_project), hosted)
    assert hosted.page(headers) == {"Queued task"}
    task.canonical_name = "Renamed task"
    db_session.add(task)
    db_session.commit()

    public_app_commit_boundary(db_session)
    outcomes = warm_publication(hosted.publication_id)
    hits = _count(PAGE, "hit")

    assert outcomes[WARMED] >= 1
    assert hosted.page(headers) == {"Renamed task"}
    assert _count(PAGE, "hit") - hits == 1


def test_warming_computes_each_read_once_and_forgets_superseded_specs(
    publisher, hosted: _App, db_session: Session, operational_project: Project, monkeypatch
) -> None:
    monkeypatch.setattr(viewer_read_warm, "host_busy", lambda session: False)
    task = _task(db_session, operational_project, "Deployed task")
    headers = _headers(publisher, _editor(db_session, operational_project), hosted)
    assert hosted.page(headers) == {"Deployed task"}
    (spec,) = viewer_read_specs.recent_specs(hosted.publication_id, within_seconds=3_600, limit=10)
    # The same read recorded by an earlier build: a different identity, same request.
    superseded = "0" * 64
    viewer_read_specs.record_use(superseded, {k: v for k, v in spec.items() if k != "identity"})
    task.canonical_name = "Redeployed task"
    db_session.add(task)
    db_session.commit()

    public_app_commit_boundary(db_session)
    outcomes = warm_publication(hosted.publication_id)
    remaining = viewer_read_specs.recent_specs(
        hosted.publication_id, within_seconds=3_600, limit=10
    )

    assert outcomes[WARMED] == 1
    assert [entry["identity"] for entry in remaining] == [spec["identity"]]
    assert hosted.page(headers) == {"Redeployed task"}


def test_warming_never_answers_one_read_with_another(
    publisher, hosted: _App, db_session: Session, operational_project: Project, monkeypatch
) -> None:
    """Two projected reads of different types, or of different fields, stay apart.

    The warmer has no request to hand the page handler. When the handler's own cache
    was keyed by that empty request, every warmed read shared one key, and an app was
    served another type's rows until the next change.
    """
    monkeypatch.setattr(viewer_read_warm, "host_busy", lambda session: False)
    task = _task(db_session, operational_project, "Call the supplier")
    db_session.add(
        Entity(
            project_id=operational_project.id,
            tenant_id=operational_project.tenant_id,
            entity_type="warm_measure",
            canonical_name="Weekly reach",
            properties={"metric": "reach"},
        )
    )
    db_session.commit()
    headers = _headers(publisher, _editor(db_session, operational_project), hosted)
    reads = [
        {"entity_type": "review_task", "fields": ["title"], "limit": 1000},
        {"entity_type": "warm_measure", "fields": ["metric"], "limit": 1000},
        {"entity_type": "warm_measure", "fields": ["other"], "limit": 1000},
    ]

    def answers() -> list[list[tuple[str, dict]]]:
        pages = [
            hosted.get("entities/page", headers, include_all=True, **read).json() for read in reads
        ]
        return [
            [(row["entity_type"], row["properties"]) for row in page["items"]] for page in pages
        ]

    before = answers()
    assert [{kind for kind, _ in page} for page in before] == [
        {"review_task"},
        {"warm_measure"},
        {"warm_measure"},
    ]
    task.canonical_name = "Call the other supplier"
    db_session.add(task)
    db_session.commit()

    # Both caches must see the change as committed, or the page handler's own cache
    # (where the reads were mixed up) stands aside and proves nothing.
    commit_boundary(db_session)
    public_app_commit_boundary(db_session)
    assert read_fence(
        db_session, project_id=operational_project.id, entity_type="warm_measure"
    ).invariant
    outcomes = warm_publication(hosted.publication_id)
    hits = _count(PAGE, "hit")

    assert outcomes[WARMED] == len(reads)
    assert answers() == before
    assert _count(PAGE, "hit") - hits == len(reads)
