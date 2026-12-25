"""Partial replay must never retire untouched mapping outputs."""

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.provenance.properties import delete_stale_tabular_property_provenance
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef
from backend.modules.ontology.tabular_mapping.identifiers.observation_cleanup import (
    revoke_unobserved_identifier_claims,
)
from backend.modules.ontology.tabular_mapping.identifiers.run_dedup import (
    prepare_materialization_identifier_claims,
)
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import (
    KIND_AFFECTED_ROW_KEY,
    AffectedRowScope,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.time_series_sql import (
    time_series_source_ref_stale_delete_statement,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import (
    source_entity,
    source_mapping,
)
from backend.tests.unit.apps.test_stage26_bounded_cleanup import _contribution, _provenance, _run

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("affected", [[], ["changed", "deleted"]])
def test_partial_scope_preserves_unaffected_outputs(
    db_session: Session, project: Project, affected
):
    table, mapping = source_mapping(
        db_session, project, entity_type="thing", identity_columns=["id"]
    )
    old = _run(db_session, project, table.id, mapping.id)
    run = _run(db_session, project, table.id, mapping.id)
    scratch = RunScratch(db_session, run_id=run.id)
    scope = AffectedRowScope(run.id, scratch.generation)
    scratch.write_keys(KIND_AFFECTED_ROW_KEY, {key: False for key in affected})
    ns = IdentityNamespace(name="scope_" + uuid.uuid4().hex, display_name="Scope")
    db_session.add(ns)
    db_session.flush()
    records = {}
    for key in ["untouched", "changed", "deleted"]:
        identity = {"id": key}
        entity = source_entity(
            project, table_id=table.id, name=key, identity=identity, entity_type="thing"
        )
        db_session.add(entity)
        db_session.flush()
        contribution = _contribution(
            db_session, project, table.id, mapping.id, old.id, entity.id, key
        )
        contribution.identity_values = identity
        db_session.add(contribution)
        claim = EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="thing",
            namespace_id=ns.id,
            namespace_name=ns.name,
            raw_value=key,
            normalized_value=key,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            source_locator={"row_key": key},
            entity_tabular_contribution_id=contribution.id,
            metadata_json={
                "mapping_id": str(mapping.id),
                "source_column": "id",
                "source": "tabular_mapping.identity_resolution",
            },
        )
        ref = EntityTimeSeriesSourceRef(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            mapping_id=mapping.id,
            datatable_id=table.id,
            definition_fingerprint="a" * 64,
            identity_filter_key=key,
            identity_filter=identity,
        )
        provenance = _provenance(db_session, project, entity.id, mapping.id, old.id)
        provenance.source_locator = {"row_key": key}
        bundle = new_relationship_bundle_value(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=None,
            mapping_id=mapping.id,
            projection_run_id=None,
            relationship_projection_run_id=None,
            source_entity_id=entity.id,
            row_key=key,
        )
        append_relationship_bundle_observation(
            bundle,
            relationship_id=uuid.uuid4(),
            target_entity_id=entity.id,
            evidence_id=uuid.uuid4(),
            mapping_ordinal=0,
            valid_from=None,
            valid_to=None,
        )
        bundle_row = TabularRelationshipBundle(**bundle)
        db_session.add_all([claim, ref, provenance, bundle_row])
        records[key] = (entity, contribution, claim, ref, provenance, bundle_row)
    db_session.commit()
    for values in records.values():
        for record in values:
            db_session.refresh(record)
    snapshots = {key: [r.model_dump() for r in values] for key, values in records.items()}
    entity, contribution, claim, *_ = records["changed"]
    removed_claim = EntityIdentifierClaim(
        **{
            **claim.model_dump(),
            "id": uuid.uuid4(),
            "raw_value": "old",
            "normalized_value": "old",
        }
    )
    db_session.add(removed_claim)
    db_session.flush()
    removed_claim_id = removed_claim.id
    result = MaterializedRows(scratch=scratch)
    result.record_materialized_entity(
        row_key="changed",
        entity=entity,
        identities={"id": "changed"},
        identity_filter={"id": "changed"},
        contribution_id=contribution.id,
        is_new=False,
    )
    result.flush_scratch()
    result.pending_reused_identifier_claim_values = [claim.model_dump()]
    prepare_materialization_identifier_claims(db_session, result)
    db_session.flush()
    scope.capture_prior_entities(
        db_session,
        mapping_id=mapping.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=None,
    )
    params = {
        "mapping_id": mapping.id,
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "project_branch_id": None,
        "run_id": run.id,
        "scratch_generation": scratch.generation,
        **scope.params(),
    }
    db_session.execute(time_series_source_ref_stale_delete_statement(affected_scope=scope), params)
    assert revoke_unobserved_identifier_claims(
        db_session, mapping=mapping, affected_scope=scope, rows=result
    ) == 2 * bool(affected)
    delete_stale_tabular_property_provenance(
        db_session,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        tenant_id=project.tenant_id,
        affected_scope=scope,
    )
    from backend.modules.ontology.projection.contract import AssetSelection, ProjectionEnvelope
    from backend.modules.ontology.tabular_mapping.common import MappingValidation
    from backend.modules.ontology.tabular_mapping.materialization.cleanup import (
        cleanup_stale_materialized_outputs,
    )
    from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
        ExistingContributionCache,
    )

    progress = []
    cleanup_stale_materialized_outputs(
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
        run=run,
        relationship_projection_envelope=ProjectionEnvelope(
            run_id=uuid.uuid4(),
            project_id=project.id,
            tenant_id=project.tenant_id,
            source=AssetSelection("datatable", table.id),
            projector_id="test",
            write_scope="test",
        ),
        affected_scope=scope,
        progress_callback=lambda *args: progress.append(args),
    )
    source_cleanup = [item for item in progress if item[0] == "cleaning_record_sources"]
    assert source_cleanup
    assert source_cleanup[0] == ("cleaning_record_sources", 0, None)
    assert all(item[2] is None for item in source_cleanup)
    db_session.commit()
    for key in ["untouched"] if affected else list(records):
        for obj, before in zip(records[key], snapshots[key]):
            db_session.refresh(obj)
            assert obj.model_dump() == before
    if affected:
        assert db_session.get(EntityIdentifierClaim, removed_claim_id).revoked_at is not None
        db_session.refresh(records["deleted"][0])
        assert records["deleted"][0].archived_at is not None
        assert db_session.get(EntityTabularContribution, snapshots["deleted"][1]["id"]) is None
        assert db_session.get(EntityTimeSeriesSourceRef, snapshots["deleted"][3]["id"]) is None
        db_session.refresh(records["changed"][2])
        assert records["changed"][2].model_dump() == snapshots["changed"][2]


def test_captured_ref_cleanup_survives_contribution_deletion_and_generation_change(
    db_session, project
):
    from sqlalchemy import delete
    from sqlmodel import col

    table, mapping = source_mapping(
        db_session, project, entity_type="thing", identity_columns=["id"]
    )
    old = _run(db_session, project, table.id, mapping.id)
    run = _run(db_session, project, table.id, mapping.id)
    entity = source_entity(
        project, table_id=table.id, name="Merged", identity={"id": "old"}, entity_type="thing"
    )
    db_session.add(entity)
    db_session.flush()
    refs = []
    for key in ["removed", "untouched"]:
        contribution = _contribution(
            db_session, project, table.id, mapping.id, old.id, entity.id, key
        )
        contribution.identity_values = {"id": key}
        db_session.add(contribution)
        ref = EntityTimeSeriesSourceRef(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            mapping_id=mapping.id,
            datatable_id=table.id,
            definition_fingerprint="a" * 64,
            identity_filter_key=key,
            identity_filter={"id": key},
        )
        db_session.add(ref)
        refs.append(ref)
    db_session.commit()
    ref_ids = [ref.id for ref in refs]
    before = db_session.get(EntityTimeSeriesSourceRef, ref_ids[1]).model_dump()
    scratch = RunScratch(db_session, run_id=run.id)
    scratch.write_keys(KIND_AFFECTED_ROW_KEY, {"removed": False})
    scope = AffectedRowScope(run.id, scratch.generation)
    scope.capture_prior_entities(
        db_session,
        mapping_id=mapping.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=None,
    )
    db_session.execute(
        delete(EntityTabularContribution).where(
            col(EntityTabularContribution.mapping_id) == mapping.id,
            col(EntityTabularContribution.row_key) == "removed",
        )
    )
    db_session.commit()
    # The failed terminal attempt must leave the old published source refs intact.
    assert db_session.get(EntityTimeSeriesSourceRef, ref_ids[0]) is not None
    from backend.modules.ontology.tabular_mapping.materialization.affected_scope import (
        cleanup_scope_intact,
    )

    assert cleanup_scope_intact(db_session, run)
    replacement = AffectedRowScope(run.id, uuid.uuid4())
    replacement.capture_prior_entities(
        db_session,
        mapping_id=mapping.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=None,
    )
    db_session.execute(
        time_series_source_ref_stale_delete_statement(affected_scope=replacement),
        {
            **replacement.params(),
            "mapping_id": mapping.id,
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "project_branch_id": None,
            "run_id": run.id,
            "scratch_generation": replacement.generation,
        },
    )
    db_session.commit()
    assert db_session.get(EntityTimeSeriesSourceRef, ref_ids[0]) is None
    assert db_session.get(EntityTimeSeriesSourceRef, ref_ids[1]).model_dump() == before

    from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey

    assert cleanup_scope_intact(db_session, run)
    db_session.execute(
        delete(TabularMaterializationRunKey).where(
            col(TabularMaterializationRunKey.run_id) == run.id,
        )
    )
    db_session.commit()
    assert not cleanup_scope_intact(db_session, run)

    certificate = dict(run.execution_options["input_delta"]["cleanup_scope"])
    with pytest.raises(RuntimeError, match="cleanup scope was reclaimed"):
        replacement.capture_prior_entities(
            db_session,
            mapping_id=mapping.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=None,
        )
    assert run.execution_options["input_delta"]["cleanup_scope"] == certificate
