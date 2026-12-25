"""Same-source entity reuse does not reuse relationship outputs or rewrite evidence."""

from __future__ import annotations

import uuid
from datetime import timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.projection.materialization_baseline import (
    certified_incremental_baseline,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation, _EntityEndpointRef
from backend.modules.ontology.tabular_mapping.identifiers.claims import TabularIdentifierClaimSpec
from backend.modules.ontology.tabular_mapping.materialization import (
    compiled_rows,
    entity_reuse,
    inserts,
)
from backend.modules.ontology.tabular_mapping.materialization.compiled_relationship_bundles import (
    compile_bundled_relationship_edges,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionRef,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.tests.unit.tabular.test_materialization_baseline import _history


@pytest.mark.parametrize("difference", ["dependency", "source", "force", "context", "policy"])
def test_entity_certificate_excludes_only_relationship_dependency_inputs(
    db_session, project, difference
):
    table, mapping, prior, current = _history(db_session, project)
    if difference != "source":
        current.source_transaction_id = prior.source_transaction_id
        table.live_transaction_id = prior.source_transaction_id
    prior.execution_options = {"relationship_dependency_fingerprint": [{"latest_run_id": "old"}]}
    current.execution_options = {"relationship_dependency_fingerprint": [{"latest_run_id": "new"}]}
    if difference == "force":
        current.execution_options["force_rebuild"] = True
    elif difference == "context":
        current.execution_options["materialization_context"] = {"policy": "changed"}
    elif difference == "policy":
        current.execution_options["projection_policy_id"] = "changed"
    db_session.add_all([prior, current, table])
    db_session.commit()
    found = entity_reuse.certified_entity_baseline(
        db_session, run=current, mapping=mapping, datatable=table
    )
    assert (found is not None) == (difference == "dependency")
    assert (
        certified_incremental_baseline(db_session, run=current, mapping=mapping, datatable=table)
        is None
    )


def _output(session, project):
    table, mapping, prior, run = _history(session, project)
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="game",
        canonical_name="Game",
        properties={},
    )
    session.add(entity)
    session.flush()
    key = _row_key(table.id, {"id": "g1"})
    contribution = EntityTabularContribution(
        project_id=project.id,
        tenant_id=project.tenant_id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        entity_id=entity.id,
        materialization_run_id=prior.id,
        row_key=key,
        source_columns={"id": "g1"},
        identity_values={"id": "g1"},
    )
    session.add(contribution)
    session.commit()
    ref = ExistingContributionRef(
        row_key=key,
        entity_id=entity.id,
        id=contribution.id,
        mapping_id=mapping.id,
        project_branch_id=None,
    )
    return table, mapping, prior, run, entity, contribution, ref


def _args(table, mapping, run, ref, *, target=None, aggregation="row_per_entity"):
    row = {"id": "g1", "target": "team", "email": ["one@example.com", "one@example.com"]}
    validation = MappingValidation(
        entity_type="game",
        identity_columns=["id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation=aggregation,
    )
    envelope = SimpleNamespace(
        project_id=mapping.project_id,
        tenant_id=mapping.tenant_id,
        project_branch_id=None,
        run_id=uuid.uuid4(),
        source=SimpleNamespace(
            asset_kind=SimpleNamespace(value="datatable"),
            asset_id=table.id,
            materialization_id=None,
        ),
    )
    resolved = (
        []
        if target is None
        else [
            SimpleNamespace(
                relationship={
                    "relationship_type": "home_team",
                    "source_columns": ["target"],
                    "target_identity_columns": ["team_id"],
                },
                target_identity_types={"team_id": "TEXT"},
                direct_target_entities_by_identity={("team",): target},
            )
        ]
    )
    return dict(
        session=MagicMock(),
        row=row,
        row_index=0,
        mapping=mapping,
        datatable=table,
        run=run,
        validation=validation,
        tenant_id=mapping.tenant_id,
        actor_id=None,
        lineage_emitter=None,
        projection_envelope=envelope,
        relationship_projection_envelope=envelope,
        resolved_relationship_mappings=resolved,
        defer_entity_lineage=True,
        source_column_names=list(row),
        projection_column_values={},
        tabular_base={},
        identifier_claim_specs=[TabularIdentifierClaimSpec("email", "email", 1.0)],
        identifier_namespaces={"email": SimpleNamespace(id=uuid.uuid4())},
        existing={ref.row_key: ref},
        precomputed_identity={"id": "g1"},
        precomputed_row_key=ref.row_key,
    )


@pytest.mark.parametrize(
    "state",
    [
        "intact",
        "archived",
        "modified",
        "contribution_changed",
        "missing",
        "wrong_type",
        "wrong_tenant",
    ],
)
def test_only_intact_scoped_outputs_enter_reuse_callsite(db_session, project, monkeypatch, state):
    table, mapping, baseline, run, entity, contribution, ref = _output(db_session, project)
    if state == "archived":
        entity.archived_at = baseline.completed_at
    elif state == "modified":
        entity.updated_at = baseline.completed_at + timedelta(seconds=1)
    elif state == "contribution_changed":
        contribution.updated_at = baseline.completed_at + timedelta(seconds=1)
    elif state == "wrong_type":
        entity.entity_type = "team"
    elif state == "wrong_tenant":
        entity.tenant_id = None
    if state == "missing":
        ref = ExistingContributionRef(
            row_key=ref.row_key,
            entity_id=uuid.uuid4(),
            id=uuid.uuid4(),
            mapping_id=mapping.id,
            project_branch_id=None,
        )
    db_session.add_all([entity, contribution])
    db_session.commit()
    reusable = entity_reuse.reusable_contribution_ids(
        db_session,
        existing={ref.row_key: ref},
        row_keys=[ref.row_key],
        mapping=mapping,
        entity_type="game",
        before=baseline.completed_at,
    )
    result = MaterializedRows(relationship_ledger_mode="bundled")
    args = _args(table, mapping, run, ref)
    compiled = []

    class NormalCompile(Exception):
        pass

    def normal(**_kwargs):
        compiled.append(True)
        raise NormalCompile()

    monkeypatch.setattr(compiled_rows, "new_tabular_entity_values", normal)
    if state == "intact":
        compiled_rows.compile_new_bundled_row(
            **args, result=result, reuse_existing=ref.id in reusable
        )
        assert not compiled
        assert result.pending_run_entities[0]["contribution_id"] == contribution.id
        assert not result.pending_existing_entity_update_values
        assert not result.pending_tabular_contribution_values
        assert not result.pending_identifier_claim_values
    else:
        assert not reusable
        with pytest.raises(NormalCompile):
            compiled_rows.compile_new_bundled_row(
                **args, result=result, reuse_existing=ref.id in reusable
            )
        assert compiled


@pytest.mark.parametrize("aggregation", ["row_per_entity", "latest_per_identity", "time_series"])
def test_reused_entity_allows_new_target_relationship_without_entity_writes(
    db_session, project, aggregation
):
    table, mapping, baseline, run, entity, contribution, ref = _output(db_session, project)
    ids = []
    for _ in range(2):
        target = _EntityEndpointRef(
            id=uuid.uuid4(), project_id=project.id, tenant_id=project.tenant_id
        )
        args = _args(table, mapping, run, ref, target=target, aggregation=aggregation)
        result = MaterializedRows(relationship_ledger_mode="bundled")
        compiled_rows.compile_new_bundled_row(**args, result=result, reuse_existing=True)
        # The separate relationship pass still compiles against the refreshed target dimension.
        compile_bundled_relationship_edges(
            row=args["row"],
            source_row=args["row"],
            row_key=ref.row_key,
            row_index=0,
            entity=result.entity_ref(ref.row_key).entity,
            mapping=mapping,
            validation=args["validation"],
            projection_envelope=args["projection_envelope"],
            relationship_projection_envelope=args["relationship_projection_envelope"],
            resolved_relationship_mappings=args["resolved_relationship_mappings"],
            result=result,
        )
        assert (
            not result.pending_new_entity_values
            and not result.pending_existing_entity_update_values
        )
        assert (
            not result.pending_tabular_contribution_values
            and not result.pending_identifier_claim_values
        )
        assert result.entity_count == 1 and ref.row_key in result.seen_entity_keys
        ids.append(result.pending_tabular_relationship_bundle_values[0]["relationship_ids"][0])
    assert ids[0] != ids[1]


def test_reused_claims_share_exact_cross_batch_dedup_without_claim_merge(
    db_session, project, monkeypatch
):
    table, mapping, baseline, run, entity, contribution, ref = _output(db_session, project)
    result = MaterializedRows(
        relationship_ledger_mode="bundled", scratch=RunScratch(db_session, run_id=run.id)
    )
    args = _args(table, mapping, run, ref)
    db_session.add(
        IdentityNamespace(
            id=args["identifier_namespaces"]["email"].id,
            tenant_id=project.tenant_id,
            name="email",
            display_name="Email",
        )
    )
    db_session.commit()
    monkeypatch.setattr(
        inserts,
        "persist_materialization_identifier_claims",
        lambda *_a: pytest.fail("reused identifier evidence reached claim MERGE"),
    )
    for batch in range(2):
        compiled_rows.compile_new_bundled_row(**args, result=result, reuse_existing=True)
        if batch == 0:
            prior_claim = {
                **result.pending_reused_identifier_claim_values[0],
                "projection_run_id": None,
            }
            db_session.add(EntityIdentifierClaim(**prior_claim))
            db_session.commit()
        inserts.persist_materialized_row_inserts(db_session, result)
        assert result.identifier_claim_count == 1
        assert not result.pending_identifier_claim_values
        result.clear_pending_writes()
    db_session.refresh(entity)
    db_session.refresh(contribution)
    assert entity.updated_at <= baseline.completed_at.replace(tzinfo=timezone.utc)
    assert contribution.materialization_run_id == baseline.id


@pytest.mark.parametrize("aggregation", ["aggregate_per_identity", "latest_per_identity"])
def test_unsupported_preparation_keeps_normal_entity_path(aggregation):
    validation = MappingValidation(
        entity_type="game",
        identity_columns=["id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation=aggregation,
    )
    assert not compiled_rows.can_compile_new_bundled_rows(
        relationship_ledger_mode="bundled",
        validation=validation,
        mapping_id=uuid.uuid4(),
        projection_envelope=SimpleNamespace(project_branch_id=None),
        relationship_projection_envelope=SimpleNamespace(project_branch_id=None),
        relationship_projection_enabled=True,
        resolved_relationship_mappings=[],
        ts_shadow_by_row_key=None,
    )
