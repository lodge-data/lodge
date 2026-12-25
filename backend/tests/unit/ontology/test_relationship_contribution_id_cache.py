from __future__ import annotations

import uuid
from typing import Any, cast

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import AssetSelection, ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.materialization import (
    relationship_contribution_cache,
)


def _envelope(project_id: uuid.UUID) -> ProjectionEnvelope:
    return ProjectionEnvelope(
        run_id=uuid.uuid4(),
        project_id=project_id,
        tenant_id=None,
        source=AssetSelection(asset_kind=AssetKind.DATATABLE, asset_id=uuid.uuid4()),
        projector_id="test",
        write_scope="test",
    )


def test_cache_queries_only_the_current_window_and_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    existing_id = uuid.uuid4()
    queried: list[set[str]] = []

    def lookup(*_args: Any, contribution_keys: set[str], **_kwargs: Any):
        queried.append(set(contribution_keys))
        return {"existing": existing_id}

    monkeypatch.setattr(
        relationship_contribution_cache,
        "relationship_contribution_ids_by_key",
        lookup,
    )
    cache = relationship_contribution_cache.RelationshipContributionIdCache(
        cast(Any, object()),
        tenant_id=None,
        project_id=project_id,
        projection_envelope=_envelope(project_id),
        scope_exists=True,
    )

    cache.prefetch({"existing", "absent"})
    assert queried == [{"existing", "absent"}]
    assert cache.get("existing") == existing_id
    assert cache.get("absent") is None
    with pytest.raises(RuntimeError, match="neither prefetched nor declared new"):
        cache.get("outside-window")

    cache.expect_new("new")
    assert "new" not in cache
    new_id = uuid.uuid4()
    cache["new"] = new_id
    assert cache["new"] == new_id
    with pytest.raises(RuntimeError, match="window was not released"):
        cache.prefetch({"next"})

    cache.release_window()
    assert len(cache) == 0
    cache.prefetch({"next"})
    assert queried[-1] == {"next"}


def test_cache_skips_lookup_when_scope_does_not_exist(monkeypatch: pytest.MonkeyPatch) -> None:
    queries: list[set[str]] = []

    def lookup(*_args: Any, contribution_keys: set[str], **_kwargs: Any):
        queries.append(set(contribution_keys))
        return {"created": created_id} if "created" in contribution_keys else {}

    created_id = uuid.uuid4()
    monkeypatch.setattr(
        relationship_contribution_cache,
        "relationship_contribution_ids_by_key",
        lookup,
    )
    project_id = uuid.uuid4()
    cache = relationship_contribution_cache.RelationshipContributionIdCache(
        cast(Any, object()),
        tenant_id=None,
        project_id=project_id,
        projection_envelope=_envelope(project_id),
        scope_exists=False,
    )
    cache.prefetch({"known-missing"})
    assert cache.get("known-missing") is None
    assert queries == []
    cache.expect_new("created")
    cache["created"] = created_id
    cache.release_window()

    cache.prefetch({"created"})
    assert queries == [{"created"}]
    assert cache["created"] == created_id


def test_cache_retains_only_one_window_across_large_prior_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 100k-key prior scope costs one query and O(window) state per window."""

    project_id = uuid.uuid4()
    query_sizes: list[int] = []

    def lookup(*_args: Any, contribution_keys: set[str], **_kwargs: Any):
        query_sizes.append(len(contribution_keys))
        return {
            key: uuid.uuid5(uuid.NAMESPACE_URL, key)
            for key in contribution_keys
            if int(key.rsplit("-", 1)[1]) % 2 == 0
        }

    monkeypatch.setattr(
        relationship_contribution_cache,
        "relationship_contribution_ids_by_key",
        lookup,
    )
    cache = relationship_contribution_cache.RelationshipContributionIdCache(
        cast(Any, object()),
        tenant_id=None,
        project_id=project_id,
        projection_envelope=_envelope(project_id),
        scope_exists=True,
    )
    peak_retained = 0
    window_size = 500
    total_keys = 100_000
    for start in range(0, total_keys, window_size):
        keys = {f"contribution-{index}" for index in range(start, start + window_size)}
        cache.prefetch(keys)
        for key in keys:
            cache.get(key)
        peak_retained = max(
            peak_retained,
            len(cache) + len(cache._expected_keys) + len(cache._new_keys),
        )
        cache.release_window()

    assert len(query_sizes) == total_keys // window_size
    assert set(query_sizes) == {window_size}
    assert peak_retained <= window_size * 2
    assert not cache
    assert not cache._expected_keys


def test_cache_preserves_exact_main_and_branch_write_scopes(
    db_session: Session,
    project: Project,
) -> None:
    source_id = uuid.uuid4()
    main_envelope = ProjectionEnvelope(
        run_id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        source=AssetSelection(asset_kind=AssetKind.DATATABLE, asset_id=source_id),
        projector_id="branch-cache-contract",
        write_scope="mapping:relationships",
    )
    main = OntologyRelationshipContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=source_id,
        contribution_key="same-key",
        relationship_type="references",
        write_scope=main_envelope.write_scope,
    )
    db_session.add(main)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Relationship cache branch",
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(main)
    db_session.refresh(branch)

    branch_envelope = ProjectionEnvelope(
        run_id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=branch.id,
        source=main_envelope.source,
        projector_id=main_envelope.projector_id,
        write_scope=main_envelope.write_scope,
    )
    with selected_branch_scope(branch.id):
        branch_contribution = OntologyRelationshipContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=source_id,
            contribution_key="same-key",
            relationship_type="references",
            write_scope=branch_envelope.write_scope,
        )
        db_session.add(branch_contribution)
        db_session.commit()
        db_session.refresh(branch_contribution)

        branch_cache = relationship_contribution_cache.RelationshipContributionIdCache(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            projection_envelope=branch_envelope,
            scope_exists=True,
        )
        branch_cache.prefetch({"same-key"})
        assert branch_cache["same-key"] == branch_contribution.id

    main_cache = relationship_contribution_cache.RelationshipContributionIdCache(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projection_envelope=main_envelope,
        scope_exists=True,
    )
    main_cache.prefetch({"same-key"})
    assert main_cache["same-key"] == main.id
