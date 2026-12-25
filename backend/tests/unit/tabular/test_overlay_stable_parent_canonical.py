from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.modules.ontology.identity_resolution.revisions.revision_components import (
    _canonical_entity_id,
    _EntityCanonicalRank,
    _MemberEvidence,
    _membership_rows_for_components,
)

pytestmark = pytest.mark.unit


def _rank(
    entity_id: uuid.UUID,
    *,
    mention_count: int,
    created_at: datetime,
) -> _EntityCanonicalRank:
    return _EntityCanonicalRank(
        type_depth=0,
        mention_count=mention_count,
        source_document_count=0,
        created_at=created_at,
        entity_id=entity_id,
        entity_type="basketball_team",
    )


def test_overlay_keeps_parent_canonical_when_new_member_has_more_mentions() -> None:
    parent_canonical = uuid.uuid4()
    parent_member = uuid.uuid4()
    new_member = uuid.uuid4()
    created_at = datetime.now(timezone.utc)
    ranks = {
        parent_canonical: _rank(parent_canonical, mention_count=1, created_at=created_at),
        parent_member: _rank(parent_member, mention_count=1, created_at=created_at),
        new_member: _rank(new_member, mention_count=100, created_at=created_at),
    }
    component = [parent_canonical, parent_member, new_member]

    assert (
        _canonical_entity_id(
            component,
            ranks_by_entity_id=ranks,
        )
        == new_member
    )
    assert (
        _canonical_entity_id(
            component,
            ranks_by_entity_id=ranks,
            preferred_entity_ids={parent_canonical},
        )
        == parent_canonical
    )

    rows = _membership_rows_for_components(
        revision=SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=uuid.uuid4(),
            project_id=uuid.uuid4(),
        ),
        timestamp=created_at,
        components=[component],
        ranks_by_entity_id=ranks,
        evidence_by_member={
            parent_member: _MemberEvidence(rank=2, decision_id=uuid.uuid4(), snapshot={}),
            new_member: _MemberEvidence(rank=0, decision_id=uuid.uuid4(), snapshot={}),
        },
        relationship_requirements_by_entity_id={},
        parent_by_type={},
        parent_canonical_ids={parent_canonical},
        parent_canonical_by_member={parent_member: parent_canonical},
    )

    assert {(row["canonical_entity_id"], row["member_entity_id"]) for row in rows} == {
        (parent_canonical, new_member)
    }


def test_overlay_rewrites_losing_parent_cluster_when_two_canonicals_merge() -> None:
    left_canonical = uuid.uuid4()
    left_member = uuid.uuid4()
    right_canonical = uuid.uuid4()
    right_member = uuid.uuid4()
    created_at = datetime.now(timezone.utc)
    ranks = {
        left_canonical: _rank(left_canonical, mention_count=10, created_at=created_at),
        left_member: _rank(left_member, mention_count=1, created_at=created_at),
        right_canonical: _rank(right_canonical, mention_count=1, created_at=created_at),
        right_member: _rank(right_member, mention_count=1, created_at=created_at),
    }

    rows = _membership_rows_for_components(
        revision=SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=uuid.uuid4(),
            project_id=uuid.uuid4(),
        ),
        timestamp=created_at,
        components=[[left_canonical, left_member, right_canonical, right_member]],
        ranks_by_entity_id=ranks,
        evidence_by_member={},
        relationship_requirements_by_entity_id={},
        parent_by_type={},
        parent_canonical_ids={left_canonical, right_canonical},
        parent_canonical_by_member={
            left_member: left_canonical,
            right_member: right_canonical,
        },
    )

    written = {(row["canonical_entity_id"], row["member_entity_id"]) for row in rows}
    assert written == {
        (left_canonical, right_canonical),
        (left_canonical, right_member),
    }


def test_overlay_does_not_elect_hidden_main_when_branch_copy_is_present() -> None:
    main_id = uuid.uuid4()
    branch_copy_id = uuid.uuid4()
    created_at = datetime.now(timezone.utc)
    ranks = {
        main_id: _rank(main_id, mention_count=100, created_at=created_at),
        branch_copy_id: _rank(branch_copy_id, mention_count=1, created_at=created_at),
    }

    assert (
        _canonical_entity_id(
            [main_id, branch_copy_id],
            ranks_by_entity_id=ranks,
            preferred_entity_ids={main_id},
            excluded_entity_ids={main_id},
        )
        == branch_copy_id
    )

    rows = _membership_rows_for_components(
        revision=SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=uuid.uuid4(),
            project_id=uuid.uuid4(),
        ),
        timestamp=created_at,
        components=[[main_id, branch_copy_id]],
        ranks_by_entity_id=ranks,
        evidence_by_member={},
        relationship_requirements_by_entity_id={},
        parent_by_type={},
        parent_canonical_ids={main_id},
        parent_canonical_by_member={},
        excluded_entity_ids={main_id},
    )
    assert {(row["canonical_entity_id"], row["member_entity_id"]) for row in rows} == {
        (branch_copy_id, main_id)
    }


def test_overlay_does_not_keep_a_retired_parent_canonical() -> None:
    retired_parent = uuid.uuid4()
    live_keeper = uuid.uuid4()
    child = uuid.uuid4()
    created_at = datetime.now(timezone.utc)
    ranks = {
        live_keeper: _rank(live_keeper, mention_count=2, created_at=created_at),
        child: _rank(child, mention_count=1, created_at=created_at),
    }

    rows = _membership_rows_for_components(
        revision=SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=uuid.uuid4(),
            project_id=uuid.uuid4(),
        ),
        timestamp=created_at,
        components=[[retired_parent, live_keeper, child]],
        ranks_by_entity_id=ranks,
        evidence_by_member={},
        relationship_requirements_by_entity_id={},
        parent_by_type={},
        parent_canonical_ids={retired_parent},
        parent_canonical_by_member={child: retired_parent},
    )

    assert {(row["canonical_entity_id"], row["member_entity_id"]) for row in rows} == {
        (live_keeper, retired_parent),
        (live_keeper, child),
    }


def test_canonical_never_elects_an_unranked_id_over_a_ranked_member() -> None:
    # When a branch accept excludes the branch-created keeper, the only candidate
    # left is the merged-away (deleted, unranked) entity, and the revision
    # insert hits the canonical foreign key.
    deleted_member = uuid.UUID("00000000-0000-0000-0000-000000000001")
    keeper = uuid.UUID("ffffffff-ffff-ffff-ffff-ffffffffffff")
    created_at = datetime.now(timezone.utc)
    ranks = {keeper: _rank(keeper, mention_count=1, created_at=created_at)}

    assert (
        _canonical_entity_id(
            [deleted_member, keeper],
            ranks_by_entity_id=ranks,
            excluded_entity_ids={keeper},
        )
        == keeper
    )
