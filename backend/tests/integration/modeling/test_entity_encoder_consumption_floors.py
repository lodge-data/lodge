"""Consumption-time read/export floors survive later input declassification."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_embeddings import EntityEmbedding
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.identity_resolution.model_result_access import (
    require_resolution_run_model_reads,
)
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.integration.access.test_model_snapshot_access import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    native_storage as native_storage,
)
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_access import native_person
from backend.tests.support.entity_encoder_input_runs import ordinary_m2_run
from backend.tests.support.entity_encoder_inputs import _provider, _refresh

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize("source", ["entity", "training_column"])
def test_new_cached_run_keeps_the_source_floor_present_when_it_consumed_public_old_vectors(
    encoder_access, monkeypatch, source
):
    f = encoder_access

    with Session(f.world.owner_engine) as owner:
        rows = [
            Entity(
                project_id=f.world.f.project,
                tenant_id=f.world.f.tenant,
                entity_type=f.contract.entity_type_name,
                canonical_name=name,
            )
            for name in ["Originally public first input", "Originally public second input"]
        ]
        owner.add_all(rows)
        owner.commit()
        entity_id = rows[0].id
    received = _provider(f, monkeypatch)
    assert _refresh(f, monkeypatch)["embedded"] == 2
    public_run, _ = ordinary_m2_run(f, monkeypatch)
    with Session(f.world.owner_engine) as owner:
        original_receipts = dict(
            owner.exec(
                select(EntityEmbedding.entity_id, EntityEmbedding.inference_request_id)
            ).all()
        )
        assert original_receipts and all(original_receipts.values())
        if source == "entity":
            required = intern_requirements(
                owner,
                f.world.f.project,
                AccessRequirements(markings=frozenset({f.world.f.marking})),
            )
            owner.execute(
                text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
                {"tuple": required, "id": entity_id},
            )
        else:
            table = owner.get(DataTable, f.world.table_id)
            table.columns = [
                {**column, "access_markings": [str(f.world.f.marking)]}
                if column["name"] == "score"
                else column
                for column in table.columns
            ]
            owner.add(table)
        owner.commit()
    f.grant(f.world.f.first, f.world.f.second, f.world.f.marking)
    protected_run, _ = ordinary_m2_run(f, monkeypatch)
    assert received.call_count == 1
    with Session(f.world.owner_engine) as owner:
        assert (
            dict(
                owner.exec(
                    select(EntityEmbedding.entity_id, EntityEmbedding.inference_request_id)
                ).all()
            )
            == original_receipts
        )
        if source == "entity":
            owner.execute(
                text("UPDATE entities SET own_access_tuple_id=NULL WHERE id=:id"), {"id": entity_id}
            )
        else:
            table = owner.get(DataTable, f.world.table_id)
            table.columns = [
                {**column, "access_markings": []} if column["name"] == "score" else column
                for column in table.columns
            ]
            owner.add(table)
        owner.commit()
    from backend.tests.integration.modeling.test_entity_encoder_context_adoption import _adopt_pass

    child_run = _adopt_pass(f, monkeypatch, protected_run)
    assert received.call_count == 1
    f.grant(f.world.f.first, f.world.f.second)
    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        require_resolution_run_model_reads(
            reader, [reader.get(EntityResolutionRun, public_run)], user=f.caller
        )
        for identity in (protected_run, child_run):
            with pytest.raises(HTTPException) as denied:
                require_resolution_run_model_reads(
                    reader, [reader.get(EntityResolutionRun, identity)], user=f.caller
                )
            assert denied.value.status_code == 403


def test_original_export_only_floor_survives_relaxation_and_successor_adoption(
    encoder_access, monkeypatch
):
    f = encoder_access
    from backend.modules.assets import AssetKind
    from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
    from backend.tests.integration.modeling.test_entity_encoder_context_adoption import _adopt_pass

    with Session(f.world.owner_engine) as owner:
        rows = [
            Entity(
                project_id=f.world.f.project,
                tenant_id=f.world.f.tenant,
                entity_type=f.contract.entity_type_name,
                canonical_name=name,
            )
            for name in ["Public first export input", "Public second export input"]
        ]
        owner.add_all(rows)
        owner.commit()
        entity_id = rows[0].id
    received = _provider(f, monkeypatch)
    assert _refresh(f, monkeypatch)["embedded"] == 2
    public_run, _ = ordinary_m2_run(f, monkeypatch)
    rule_id = uuid.uuid4()
    requirement = AccessRequirements(markings=frozenset({f.world.f.marking}))
    with Session(f.world.owner_engine) as owner:
        set_rule_operations(
            owner,
            f.world.f.project,
            AssetKind.ENTITY,
            entity_id,
            rule_id,
            frozenset({"export"}),
            requirement,
            {},
        )
        owner.commit()
    protected_run, _ = ordinary_m2_run(f, monkeypatch)
    assert received.call_count == 1
    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        require_resolution_run_model_reads(
            reader, [reader.get(EntityResolutionRun, protected_run)], user=f.caller
        )
        with pytest.raises(HTTPException) as export:
            require_resolution_run_model_reads(
                reader,
                [reader.get(EntityResolutionRun, protected_run)],
                user=f.caller,
                operation="export",
            )
        assert export.value.status_code == 403
    with Session(f.world.owner_engine) as owner:
        set_rule_operations(
            owner,
            f.world.f.project,
            AssetKind.ENTITY,
            entity_id,
            rule_id,
            frozenset(),
            AccessRequirements(),
            {},
        )
        owner.commit()
    child = _adopt_pass(f, monkeypatch, protected_run)
    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        require_resolution_run_model_reads(
            reader, [reader.get(EntityResolutionRun, public_run)], user=f.caller, operation="export"
        )
        for run_id in (protected_run, child):
            row = reader.get(EntityResolutionRun, run_id)
            require_resolution_run_model_reads(reader, [row], user=f.caller)
            with pytest.raises(HTTPException) as export:
                require_resolution_run_model_reads(reader, [row], user=f.caller, operation="export")
            assert export.value.status_code == 403


@pytest.mark.parametrize("capture", ["admission", "execution"])
def test_direct_inference_admitted_under_a_current_training_column_keeps_that_floor(
    encoder_access, monkeypatch, capture
):
    f = encoder_access
    from backend.models.modeling.serving import ModelInferenceRequest
    from backend.modules.modeling import inference

    _provider(f, monkeypatch)
    with Session(f.world.owner_engine) as owner:
        table = owner.get(DataTable, f.world.table_id)
        table.columns = [
            {**column, "access_markings": [str(f.world.f.marking)]}
            if column["name"] == "score" and capture == "admission"
            else column
            for column in table.columns
        ]
        owner.add(table)
        owner.commit()
    f.grant(f.world.f.first, f.world.f.second, f.world.f.marking)
    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        admitted = inference.admit_inference(
            reader,
            deployment_id=f.case.deployment,
            actor_id=f.requester,
            idempotency_key="actual-current-training-column-admission",
            rows=[{"text": "Complete native direct input"}],
        )
        reader.commit()
        if capture == "execution":
            with Session(f.world.owner_engine) as owner:
                table = owner.get(DataTable, f.world.table_id)
                table.columns = [
                    {**column, "access_markings": [str(f.world.f.marking)]}
                    if column["name"] == "score"
                    else column
                    for column in table.columns
                ]
                owner.add(table)
                owner.commit()
        assert inference.execute_inference(admitted.request_id).predictions
    with Session(f.world.owner_engine) as owner:
        table = owner.get(DataTable, f.world.table_id)
        table.columns = [
            {**column, "access_markings": []} if column["name"] == "score" else column
            for column in table.columns
        ]
        owner.add(table)
        owner.commit()
    f.grant(f.world.f.first, f.world.f.second)
    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        with pytest.raises(HTTPException) as denied:
            inference._request_response(
                reader, reader.get(ModelInferenceRequest, admitted.request_id)
            )
        assert denied.value.status_code == 403
