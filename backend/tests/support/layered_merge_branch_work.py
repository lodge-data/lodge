"""Branch-side work of the layered-merge fixture (see ``layered_merge_fixture``)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_embeddings import EMBEDDING_DIMENSION, EntityEmbedding
from backend.models.knowledge.entity_geo_positions import (
    PLACEMENT_STATUS_PLACED,
    EntityGeoPosition,
)
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.identity_resolution_identity import EntityIdentifierClaim
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    EntityTimeSeriesPropertyRef,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
    EntityTimeSeriesSourceRefCoverage,
)
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_branch_deletion,
    record_working_copy_change,
)
from backend.tests.support.layered_merge_rows import (
    FINGERPRINT,
    LayeredMergeFixture,
    edge_row,
    entity_row,
    relationship_row,
    value_row,
)


def build_committed_work(
    session: Session,
    fixture: LayeredMergeFixture,
    main: dict[str, Any],
) -> None:
    project, branch, add = fixture.project, fixture.branch, fixture.add
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    labelled = {**scoped, "project_branch_id": branch.id}
    new = add(session, "new", entity_row(fixture, "branch_new", project_branch_id=branch.id))
    peer = add(session, "peer", entity_row(fixture, "branch_peer", project_branch_id=branch.id))
    run = add(
        session,
        "materialization_run",
        TabularOntologyMaterializationRun(
            **labelled,
            datatable_id=main["source"].id,
            mapping_id=main["mapping"].id,
            schema_fingerprint="schema",
            status="completed",
        ),
    )
    table_scope = {
        "datatable_id": main["source"].id,
        "mapping_id": main["mapping"].id,
        "materialization_run_id": run.id,
    }
    _created_entity_facts(session, fixture, main, new, labelled, table_scope)
    _created_relationship(session, fixture, main, (new, peer), labelled, table_scope)
    edit = _copy_on_write_and_deletes(session, fixture, main, new, labelled)
    _working_copy_source_facts(session, fixture, main, edit, labelled, table_scope)
    _timeseries_and_lineage(session, fixture, main, new, run, labelled)


def _created_entity_facts(
    session: Session,
    fixture: LayeredMergeFixture,
    main: dict[str, Any],
    new: Entity,
    labelled: dict[str, Any],
    table_scope: dict[str, Any],
) -> None:
    add, branch = fixture.add, fixture.branch
    add(
        session,
        "new_status",
        value_row(fixture, "status", "new", entity=new, project_branch_id=branch.id),
    )
    add(
        session,
        "new_profile",
        EntityProfile(**labelled, entity_id=new.id, display_name="New", source_fingerprint="new"),
    )
    add(
        session,
        "new_embedding",
        EntityEmbedding(
            **labelled,
            entity_id=new.id,
            entity_type_name="player",
            model_version="fixture-v1",
            rendered_hash="new",
            embedding=[0.5] * EMBEDDING_DIMENSION,
        ),
    )
    add(
        session,
        "new_claim",
        EntityIdentifierClaim(
            **labelled,
            entity_id=new.id,
            entity_type_name="player",
            namespace_id=main["namespace"].id,
            namespace_name=main["namespace"].name,
            raw_value="P-1",
            normalized_value="p-1",
            confidence=1.0,
        ),
    )
    add(
        session,
        "new_entity_contribution",
        OntologyEntityContribution(
            **labelled,
            source_asset_kind="datatable",
            source_asset_id=main["source"].id,
            contribution_key="row-1",
            extractor_id="fixture",
            entity_type="player",
            entity_name="branch_new",
            canonical_entity_id=new.id,
        ),
    )
    add(
        session,
        "new_geo",
        EntityGeoPosition(
            **labelled,
            entity_id=new.id,
            binding_kind="lat_lon",
            placement_status=PLACEMENT_STATUS_PLACED,
            lon=1.0,
            lat=2.0,
            min_lon=1.0,
            min_lat=2.0,
            max_lon=1.0,
            max_lat=2.0,
        ),
    )
    add(
        session,
        "new_state",
        OntologyObjectState(**labelled, entity_id=new.id, entity_type="player", state="active"),
    )
    add(
        session,
        "new_timeseries_ref",
        EntityTimeSeriesPropertyRef(
            **labelled,
            **table_scope,
            entity_id=new.id,
            property_name="points",
            timestamp_column="game_date",
            value_column="points",
            value_type="number",
        ),
    )
    add(
        session,
        "new_tabular_row",
        EntityTabularContribution(
            **labelled,
            **table_scope,
            entity_id=new.id,
            row_key="row-1",
            source_columns={"name": "branch_new"},
            identity_values={"id": "new"},
            source_asset_kind="datatable",
            source_asset_id=main["source"].id,
        ),
    )


def _created_relationship(
    session: Session,
    fixture: LayeredMergeFixture,
    main: dict[str, Any],
    endpoints: tuple[Entity, Entity],
    labelled: dict[str, Any],
    table_scope: dict[str, Any],
) -> None:
    add, branch = fixture.add, fixture.branch
    new, peer = endpoints
    works_with = add(
        session,
        "works_with",
        relationship_row(fixture, new, peer, "works_with", project_branch_id=branch.id),
    )
    add(
        session,
        "works_with_since",
        value_row(fixture, "since", "2020", relationship=works_with, project_branch_id=branch.id),
    )
    add(
        session,
        "works_with_contribution",
        OntologyRelationshipContribution(
            **labelled,
            source_asset_kind="datatable",
            source_asset_id=main["source"].id,
            contribution_key="row-1:works_with",
            relationship_type="works_with",
            from_entity_id=new.id,
            to_entity_id=peer.id,
            relationship_id=works_with.id,
        ),
    )
    tabular_row = add(
        session,
        "works_with_tabular_row",
        EntityTabularContribution(
            **labelled,
            **table_scope,
            relationship_id=works_with.id,
            row_key="row-1:works_with",
            source_columns={"peer": "branch_peer"},
            identity_values={"id": "works_with"},
            source_asset_kind="datatable",
            source_asset_id=main["source"].id,
        ),
    )
    assertion_id = uuid.uuid5(uuid.NAMESPACE_URL, f"{branch.id}:works_with")
    fixture.labels[assertion_id] = "works_with_assertion"
    session.add(
        TabularRelationshipAssertion(
            branch_scope_id=branch.id,
            project_branch_id=branch.id,
            assertion_id=assertion_id,
            evidence_id=tabular_row.id,
            contribution_key="row-1:works_with",
            entity_tabular_contribution_id=tabular_row.id,
            relationship_id=works_with.id,
            join_table_id=main["source"].id,
            source_columns=["peer"],
        )
    )


def _copy_on_write_and_deletes(
    session: Session,
    fixture: LayeredMergeFixture,
    main: dict[str, Any],
    new: Entity,
    labelled: dict[str, Any],
) -> None:
    add, branch = fixture.add, fixture.branch
    edit = ensure_working_copy(
        session, main["edit"], resource_kind="entity", display_name="main_edit"
    )
    edit.properties = {"tier": "gold"}
    session.add(edit)
    record_working_copy_change(session, edit, resource_kind="entity", display_name="main_edit")
    add(
        session,
        "edit_status",
        value_row(fixture, "status", "branch", entity=edit, project_branch_id=branch.id),
    )
    add(
        session,
        "edit_profile",
        EntityProfile(
            **labelled, entity_id=edit.id, display_name="Branch edit", source_fingerprint="edit"
        ),
    )
    add(
        session,
        "reports_to",
        relationship_row(fixture, new, edit, "reports_to", project_branch_id=branch.id),
    )
    add(
        session,
        "keep_score",
        value_row(fixture, "score", "7", entity=main["keep"], project_branch_id=branch.id),
    )
    add(
        session,
        "keep_profile",
        EntityProfile(
            **labelled, entity_id=main["keep"].id, display_name="Keep", source_fingerprint="keep"
        ),
    )
    duplicate = relationship_row(
        fixture, main["keep"], main["edit"], "knows", project_branch_id=branch.id
    )
    add(session, "branch_duplicate", duplicate)
    for name in ("delete", "gone"):
        record_branch_deletion(
            session, main[name], resource_kind="entity", display_name=f"main_{name}"
        )
    return edit


def _working_copy_source_facts(
    session: Session,
    fixture: LayeredMergeFixture,
    main: dict[str, Any],
    edit: Entity,
    labelled: dict[str, Any],
    table_scope: dict[str, Any],
) -> None:
    """Source-backed facts the branch writes on working copies of Main rows.

    A mapping run on the branch that resolves a source row to a Main entity it
    has copied writes the row's tabular contribution, time-series ref and
    observations on the copy; one that re-asserts a copied Main relationship
    writes its contributions and compact assertion on that copy.
    """

    add, branch = fixture.add, fixture.branch
    add(
        session,
        "edit_tabular_row",
        EntityTabularContribution(
            **labelled,
            **table_scope,
            entity_id=edit.id,
            row_key="row-edit",
            source_columns={"name": "branch_edit"},
            identity_values={"id": "edit"},
            source_asset_kind="datatable",
            source_asset_id=main["source"].id,
        ),
    )
    add(
        session,
        "edit_timeseries_ref",
        EntityTimeSeriesPropertyRef(
            **labelled,
            **table_scope,
            entity_id=edit.id,
            property_name="points",
            timestamp_column="game_date",
            value_column="points",
            value_type="number",
        ),
    )
    add(
        session,
        "edit_observation",
        EntityTimeSeriesObservation(
            **labelled,
            entity_id=edit.id,
            property_name="points",
            observed_at=datetime(2026, 1, 10, tzinfo=timezone.utc),
            value=12,
            value_type="number",
            deduplication_key="game-1",
            evidence="Box score, game 1",
        ),
    )
    partner = ensure_working_copy(
        session, main["partner"], resource_kind="relationship", display_name="main_partner"
    )
    partner.properties = {"since": "2024"}
    session.add(partner)
    record_working_copy_change(
        session, partner, resource_kind="relationship", display_name="main_partner"
    )
    add(
        session,
        "partner_contribution",
        OntologyRelationshipContribution(
            **labelled,
            source_asset_kind="datatable",
            source_asset_id=main["source"].id,
            contribution_key="row-partner:partners_with",
            relationship_type="partners_with",
            from_entity_id=main["keep"].id,
            to_entity_id=main["edit"].id,
            relationship_id=partner.id,
        ),
    )
    tabular_row = add(
        session,
        "partner_tabular_row",
        EntityTabularContribution(
            **labelled,
            **table_scope,
            relationship_id=partner.id,
            row_key="row-partner",
            relationship_key="row-partner:partners_with",
            source_columns={"partner": "main_edit"},
            identity_values={"id": "partner"},
            source_asset_kind="datatable",
            source_asset_id=main["source"].id,
        ),
    )
    assertion_id = uuid.uuid5(uuid.NAMESPACE_URL, f"{branch.id}:partners_with")
    fixture.labels[assertion_id] = "partner_assertion"
    session.add(
        TabularRelationshipAssertion(
            branch_scope_id=branch.id,
            project_branch_id=branch.id,
            assertion_id=assertion_id,
            evidence_id=tabular_row.id,
            contribution_key="row-partner:partners_with",
            entity_tabular_contribution_id=tabular_row.id,
            relationship_id=partner.id,
            join_table_id=main["source"].id,
            source_columns=["partner"],
        )
    )
    session.flush()


def _timeseries_and_lineage(
    session: Session,
    fixture: LayeredMergeFixture,
    main: dict[str, Any],
    new: Entity,
    run: TabularOntologyMaterializationRun,
    labelled: dict[str, Any],
) -> None:
    add = fixture.add
    add(
        session,
        "branch_definition",
        EntityTimeSeriesPropertyDefinition(
            **labelled,
            mapping_id=main["mapping"].id,
            definition_fingerprint=FINGERPRINT,
            property_name="points",
            timestamp_column="game_date",
            value_column="points",
            value_type="number",
        ),
    )
    add(
        session,
        "branch_source",
        EntityTimeSeriesSourceRef(
            **labelled,
            entity_id=new.id,
            mapping_id=main["mapping"].id,
            datatable_id=main["source"].id,
            definition_fingerprint=FINGERPRINT,
            identity_filter_key="branch",
            identity_filter={"team": "branch"},
        ),
    )
    add(
        session,
        "branch_coverage",
        EntityTimeSeriesSourceRefCoverage(
            **labelled,
            mapping_id=main["mapping"].id,
            materialization_run_id=run.id,
            definition_fingerprint=FINGERPRINT,
            source_count=1,
            definition_count=1,
        ),
    )
    add(session, "new_lineage", edge_row(fixture, main["source"], new))


def build_uncommitted_work(
    session: Session,
    fixture: LayeredMergeFixture,
    main: dict[str, Any],
) -> None:
    branch, add = fixture.branch, fixture.add
    draft = add(session, "draft", entity_row(fixture, "branch_draft", project_branch_id=branch.id))
    add(
        session,
        "draft_status",
        value_row(fixture, "status", "draft", entity=draft, project_branch_id=branch.id),
    )
    add(session, "draft_lineage", edge_row(fixture, main["source"], draft))
    edit = ensure_working_copy(
        session, main["draft_edit"], resource_kind="entity", display_name="main_draft_edit"
    )
    edit.properties = {"tier": "draft"}
    session.add(edit)
    record_working_copy_change(
        session, edit, resource_kind="entity", display_name="main_draft_edit"
    )
    # Uncommitted: the copy's edit and its source facts stay behind together.
    add(
        session,
        "draft_edit_tabular_row",
        EntityTabularContribution(
            tenant_id=fixture.project.tenant_id,
            project_id=fixture.project.id,
            project_branch_id=branch.id,
            datatable_id=main["source"].id,
            mapping_id=main["mapping"].id,
            materialization_run_id=main["run_id"],
            entity_id=edit.id,
            row_key="row-draft-edit",
            source_columns={"name": "draft_edit"},
            identity_values={"id": "draft_edit"},
            source_asset_kind="datatable",
            source_asset_id=main["source"].id,
        ),
    )
    record_branch_deletion(
        session, main["draft_delete"], resource_kind="entity", display_name="main_draft_delete"
    )


__all__ = ["build_committed_work", "build_uncommitted_work"]
