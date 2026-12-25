"""Rebuilding one table slice preserves other slices' accepted evidence."""

import uuid

import pytest
from sqlmodel import Session

from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.projection.contract import AssetSelection, ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.cleanup import (
    cleanup_stale_materialized_outputs,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionCache,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import (
    source_entity,
    source_mapping,
)
from backend.tests.unit.apps.test_stage26_bounded_cleanup import _contribution, _run

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("sibling_status", ["active", "retired"])
def test_cleanup_removes_only_matching_inactive_predecessors(
    db_session: Session, project: Project, sibling_status: str
) -> None:
    table, mapping = source_mapping(
        db_session, project, entity_type="thing", identity_columns=["id"]
    )
    mapping.mapping_config = {**mapping.mapping_config, "row_filter": {"side": True}}
    db_session.add(mapping)
    entity = source_entity(
        project, table_id=table.id, name="One", identity={"id": "one"}, entity_type="thing"
    )
    db_session.add(entity)
    db_session.flush()
    current_run = _run(db_session, project, table.id, mapping.id)
    current = _contribution(
        db_session, project, table.id, mapping.id, current_run.id, entity.id, "current"
    )
    projection = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=table.id,
        projector_id="test",
        write_scope="test",
    )
    db_session.add(projection)
    db_session.flush()
    current.projection_run_id = projection.id
    db_session.add(current)
    records = {}
    for version, (label, status, side) in enumerate(
        [
            ("predecessor", "superseded", " TRUE "),
            ("sibling", sibling_status, False),
            ("live", "active", True),
        ],
        2,
    ):
        other = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            version=version,
            status=status,
            name=label,
            schema_fingerprint=mapping.schema_fingerprint,
            mapping_config={**mapping.mapping_config, "row_filter": {"side": side}},
        )
        db_session.add(other)
        db_session.flush()
        old_run = _run(db_session, project, table.id, other.id)
        contribution = _contribution(
            db_session, project, table.id, other.id, old_run.id, entity.id, "current"
        )
        value = new_relationship_bundle_value(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=None,
            mapping_id=other.id,
            projection_run_id=None,
            relationship_projection_run_id=None,
            source_entity_id=entity.id,
            row_key="current",
        )
        append_relationship_bundle_observation(
            value,
            relationship_id=uuid.uuid4(),
            target_entity_id=entity.id,
            evidence_id=uuid.uuid4(),
            mapping_ordinal=0,
            valid_from=None,
            valid_to=None,
        )
        bundle = TabularRelationshipBundle(**value)
        db_session.add(bundle)
        records[label] = (other.id, contribution.id, (bundle.branch_scope_id, bundle.bundle_id))
    db_session.commit()
    result = MaterializedRows(
        relationship_ledger_mode="bundled", entity_count=1, seen_entity_keys={"current"}
    )
    result.record_materialized_entity(
        row_key="current",
        entity=entity,
        identities={"id": "one"},
        identity_filter={"id": "one", "side": True},
        contribution_id=current.id,
        is_new=False,
    )
    summary = cleanup_stale_materialized_outputs(
        db_session,
        mapping=mapping,
        datatable=table,
        validation=MappingValidation("thing", ["id"], None, [], []),
        tenant_id=project.tenant_id,
        datatable_had_prior_tabular_contributions=True,
        existing=ExistingContributionCache(
            db_session,
            datatable_id=table.id,
            entity_types={"thing"},
            tenant_id=project.tenant_id,
            project_id=project.id,
            release_windows=True,
        ),
        row_result=result,
        relationship_ledger_mode="bundled",
        run=current_run,
        relationship_projection_envelope=ProjectionEnvelope(
            run_id=projection.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            source=AssetSelection("datatable", table.id),
            projector_id="test",
            write_scope="test",
        ),
    )
    db_session.commit()
    db_session.expire_all()
    predecessor_id, predecessor_contribution, predecessor_bundle = records["predecessor"]
    _, sibling_contribution, sibling_bundle = records["sibling"]
    assert summary.predecessor_mapping_ids == [predecessor_id]
    assert db_session.get(EntityTabularContribution, predecessor_contribution) is None
    assert db_session.get(TabularRelationshipBundle, predecessor_bundle) is None
    assert db_session.get(EntityTabularContribution, sibling_contribution) is not None
    assert db_session.get(TabularRelationshipBundle, sibling_bundle) is not None
    _, live_contribution, live_bundle = records["live"]
    assert db_session.get(EntityTabularContribution, live_contribution) is not None
    assert db_session.get(TabularRelationshipBundle, live_bundle) is not None
    assert db_session.get(EntityTabularContribution, current.id) is not None
