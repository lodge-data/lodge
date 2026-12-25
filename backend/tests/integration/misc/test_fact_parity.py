"""An activation that would lose or move an attached fact is refused.

``fact_parity`` counts, per affected entity, the rows every registry table
attaches to it before and after the activation. These tests pin that a
real merge keeps every count (history included), that a fold may add a row
but never lose one, and that an activation or a decision fold which drops a
fact fails.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, delete

from backend.models.assets.tags import AssetTag
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.fact_parity import (
    FactParityError,
    assert_fact_parity,
    assert_fact_parity_since,
    count_entity_facts,
    snapshot_entity_facts,
)
from backend.modules.ontology.identity_resolution.revisions import revisions_lifecycle_ops
from backend.modules.ontology.resolution import decision_activation
from backend.tests.integration.branches.test_logical_merge_facts import _merge, _person
from backend.tests.support.guest_access import owner_role

pytestmark = pytest.mark.integration


def _tag(session: Session, project: Project, entity_id: uuid.UUID, label: str) -> None:
    with owner_role(session):
        session.add(
            AssetTag(
                tenant_id=project.tenant_id,
                project_id=project.id,
                asset_kind=AssetKind.ENTITY.value,
                asset_id=entity_id,
                label=label,
            )
        )
        session.flush()


def test_a_merge_keeps_every_attached_fact_including_history(
    db_session: Session, project: Project
) -> None:
    keeper = _person(db_session, project, "Parity Keeper")
    duplicate = _person(db_session, project, "Parity Duplicate")
    _tag(db_session, project, keeper.id, "keeper-label")
    _tag(db_session, project, duplicate.id, "duplicate-label")
    ids = [keeper.id, duplicate.id]
    with owner_role(db_session):
        before = count_entity_facts(db_session, ids, include_history=True)
    assert before[("asset_tags", "asset_id", duplicate.id)] == 1

    _merge(db_session, project, keeper, duplicate)

    with owner_role(db_session):
        after = count_entity_facts(db_session, ids, include_history=True)
        assert_fact_parity(before=before, after=after)
    assert after[("asset_tags", "asset_id", duplicate.id)] == 1


def test_counting_an_activation_of_many_entities_stages_the_ids(
    db_session: Session, project: Project
) -> None:
    """A branch's first revision restates every inherited merge, so the
    counted set can be hundreds of thousands of ids. They are staged in
    batches rather than bound into each column's subquery, which built a
    query Postgres could not allocate on a large project."""

    tagged = _person(db_session, project, "Parity Many")
    _tag(db_session, project, tagged.id, "many-label")
    untouched = [uuid.uuid4() for _ in range(25_000)]
    with owner_role(db_session):
        counts = count_entity_facts(db_session, [*untouched, tagged.id])
        # Counted again in the same session, as an activation does after it writes.
        again = count_entity_facts(db_session, [*untouched, tagged.id])
    assert counts[("asset_tags", "asset_id", tagged.id)] == 1
    assert {key[2] for key in counts} == {tagged.id}
    assert again == counts


def test_a_snapshot_compares_many_entities_in_postgres(
    db_session: Session, project: Project
) -> None:
    """The before-counts stay in Postgres and only changed keys come back, so
    an activation of hundreds of thousands of entities does not hold both
    counts in the worker."""

    kept = _person(db_session, project, "Snapshot Kept")
    dropped = _person(db_session, project, "Snapshot Dropped")
    _tag(db_session, project, kept.id, "kept-label")
    _tag(db_session, project, dropped.id, "dropped-label")
    ids = [*(uuid.uuid4() for _ in range(25_000)), kept.id, dropped.id]
    with owner_role(db_session):
        assert_fact_parity_since(db_session, snapshot_entity_facts(db_session, ids))

        snapshot = snapshot_entity_facts(db_session, ids)
        db_session.execute(delete(AssetTag).where(col(AssetTag.asset_id) == dropped.id))
        with pytest.raises(
            FactParityError, match=f"1 attached facts: asset_tags.asset_id on {dropped.id}: 1 -> 0"
        ):
            assert_fact_parity_since(db_session, snapshot)


def test_a_fold_may_add_a_row_but_never_lose_one() -> None:
    survivor, member = uuid.uuid4(), uuid.uuid4()
    profile_survivor = ("entity_profiles", "entity_id", survivor)
    profile_member = ("entity_profiles", "entity_id", member)

    assert_fact_parity(before={profile_member: 1}, after={profile_member: 1, profile_survivor: 1})
    with pytest.raises(FactParityError, match="entity_profiles.entity_id"):
        assert_fact_parity(before={profile_member: 1}, after={})


def test_a_moved_or_added_read_through_fact_is_refused() -> None:
    survivor, member = uuid.uuid4(), uuid.uuid4()
    tag_on_member = ("asset_tags", "asset_id", member)
    tag_on_survivor = ("asset_tags", "asset_id", survivor)

    with pytest.raises(FactParityError, match="2 attached facts"):
        assert_fact_parity(before={tag_on_member: 1}, after={tag_on_survivor: 1})
    with pytest.raises(FactParityError, match="1 attached facts"):
        assert_fact_parity(before={tag_on_member: 1}, after={tag_on_member: 2})


def test_an_activation_that_drops_a_fact_is_refused(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    keeper = _person(db_session, project, "Gate Keeper")
    duplicate = _person(db_session, project, "Gate Duplicate")
    _tag(db_session, project, duplicate.id, "kept-label")
    real_apply = revisions_lifecycle_ops.apply_read_model

    def apply_and_drop_a_tag(session: Session, **kwargs: object) -> None:
        real_apply(session, **kwargs)  # type: ignore[arg-type]
        session.execute(delete(AssetTag).where(col(AssetTag.asset_id) == duplicate.id))

    monkeypatch.setattr(revisions_lifecycle_ops, "apply_read_model", apply_and_drop_a_tag)

    with pytest.raises(FactParityError, match=f"asset_tags.asset_id on {duplicate.id}: 1 -> 0"):
        _merge(db_session, project, keeper, duplicate)


def test_a_decision_fold_that_drops_a_fact_is_refused(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    keeper = _person(db_session, project, "Fold Keeper")
    duplicate = _person(db_session, project, "Fold Duplicate")
    _tag(db_session, project, duplicate.id, "kept-label")
    real_carry = decision_activation._carry_marking_sources

    def carry_and_drop_a_tag(session: Session, **kwargs: object) -> None:
        real_carry(session, **kwargs)  # type: ignore[arg-type]
        session.execute(delete(AssetTag).where(col(AssetTag.asset_id) == duplicate.id))

    monkeypatch.setattr(decision_activation, "_carry_marking_sources", carry_and_drop_a_tag)

    with pytest.raises(FactParityError, match=f"asset_tags.asset_id on {duplicate.id}: 1 -> 0"):
        _merge(db_session, project, keeper, duplicate)
