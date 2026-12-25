"""Current column policy and changed immutable heads keep canonical model input floors."""

import uuid

import pandas as pd
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.access.row_provenance import ROW_PROVENANCE_COLUMN
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN
from backend.core.tables.transactions import commit_snapshot
from backend.models.modeling.lifecycle import ModelVersion
from backend.models.modeling.serving import ModelInferenceRequest
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.modeling import inference, snapshot_inputs
from backend.modules.modeling.serving_intents import require_serving_intent
from backend.modules.modeling.snapshot_access import require_version
from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.table_row_access import (
    apply_table_row_rule,
    row_signer,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.integration.access.test_model_serving_access import _admit, _provider
from backend.tests.integration.access.test_model_serving_access import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_model_serving_access import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.access.test_model_serving_access import (
    native_storage as native_storage,
)
from backend.tests.integration.access.test_model_serving_access import storage as storage
from backend.tests.integration.access.test_model_serving_access import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    _progress,
    complete_rule,
    save_rule,
    system,
)
from backend.tests.support.model_serving_access import serving_case

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize("operation", ["read", "export"])
def test_same_head_metadata_change_still_enforces_non_schema_column_tuples(
    world, monkeypatch, operation
):
    w = world
    with serving_case(w, monkeypatch, retain_training_source=True) as case:
        with w.as_viewer() as reader:
            assert require_version(reader.session, reader.session.get(ModelVersion, case.version))
        with Session(w.owner_engine) as owner:
            table = owner.get(DataTable, w.table_id)
            original_head = table.live_transaction_id
            table.columns = [
                {**column, "description": "Updated operator label"} for column in table.columns
            ]
            owner.add(table)
            requirement = AccessRequirements(markings=frozenset({w.f.marking}))
            if operation == "read":
                set_rule_properties(
                    owner,
                    w.f.project,
                    AssetKind.DATATABLE,
                    table.id,
                    uuid.uuid4(),
                    {"score": requirement},
                )
            else:
                set_rule_operations(
                    owner,
                    w.f.project,
                    AssetKind.DATATABLE,
                    table.id,
                    uuid.uuid4(),
                    frozenset({"export"}),
                    AccessRequirements(),
                    {"score": requirement},
                )
            owner.commit()
            assert owner.get(DataTable, table.id).live_transaction_id == original_head

        def no_rescan(*args, **kwargs):
            pytest.fail(
                "Canonical current metadata checks must not replay an unchanged immutable head"
            )

        monkeypatch.setattr(snapshot_inputs, "open_governed_table_selection", no_rescan)
        monkeypatch.setattr(snapshot_inputs, "scan_input_binding", no_rescan)
        with w.as_viewer() as reader:
            version = reader.session.get(ModelVersion, case.version)
            if operation == "export":
                require_version(reader.session, version)
            with pytest.raises(HTTPException) as denied:
                require_version(reader.session, version, operation=operation)
            assert denied.value.status_code == 403
        w.grant(w.f.first, w.f.second, w.f.marking)
        with w.as_viewer() as reader:
            evidence = require_version(
                reader.session, reader.session.get(ModelVersion, case.version), operation=operation
            )
            assert evidence[operation + "_tuples"]


def authenticate_training_head(w, monkeypatch):
    w.grant(w.f.first, w.f.second)
    with system(monkeypatch), Session(w.owner_engine) as owner:
        rule = save_rule(owner, w, key="first", name="Authenticated historical schema input")
        apply_table_row_rule(owner, w.f.project, rule, _progress(w, owner))
        complete_rule(owner, rule)
    return rule


def replace_authenticated_head(w, monkeypatch, case, rule):
    with w.as_viewer() as reader:
        with open_governed_table_selection(
            reader.session, reader.table, case.user, operation="read", complete=True
        ) as selection:
            rows = [row for batch in selection for row in batch.source_rows.to_pylist()]
    with system(monkeypatch), Session(w.owner_engine) as owner:
        table = owner.get(DataTable, w.table_id)
        signer = row_signer(owner, w.f.project, table.id)
        sources = [signer.sources(row) for row in rows]
        rows.append(
            {
                "id": 100,
                "score": 100,
                "name": "Later public input",
                INTERNAL_ROW_ID_COLUMN: str(uuid.uuid4()),
            }
        )
        sources.append({})
        for row, source in zip(rows, sources, strict=True):
            row[ROW_PROVENANCE_COLUMN] = signer.stamp(row, source)
        commit_snapshot(
            owner,
            datatable_id=table.id,
            df=pd.DataFrame(rows),
            schema_snapshot=table.columns,
            idempotency_key="authenticated-schema-head-change",
        )
        owner.commit()
        apply_table_row_rule(owner, w.f.project, rule, _progress(w, owner))
        complete_rule(owner, rule)


def test_changed_authenticated_head_can_admit_then_keep_current_schema_floor(world, monkeypatch):
    w = world
    rule = authenticate_training_head(w, monkeypatch)
    with serving_case(w, monkeypatch, retain_training_source=True) as case:
        replace_authenticated_head(w, monkeypatch, case, rule)
        with Session(w.owner_engine) as owner:
            table = owner.get(DataTable, w.table_id)
            table.columns = [
                {**column, "access_markings": [str(w.f.marking)]}
                if column["name"] == "score"
                else column
                for column in table.columns
            ]
            owner.add(table)
            owner.commit()
        w.grant(w.f.first, w.f.second, w.f.marking)
        with w.as_viewer() as reader:
            count = text("SELECT count(*) FROM access_tuples WHERE project_id=:project")
            before = reader.session.scalar(count, {"project": w.f.project})
            require_version(reader.session, reader.session.get(ModelVersion, case.version))
            assert reader.session.scalar(count, {"project": w.f.project}) == before
        _provider(monkeypatch, case)
        request_id = _admit(w, case, key="changed-authenticated-schema-head")
        with w.as_viewer():
            assert inference.execute_inference(request_id).predictions
        with Session(w.owner_engine) as owner:
            table = owner.get(DataTable, w.table_id)
            table.columns = [
                {**column, "access_markings": []} if column["name"] == "score" else column
                for column in table.columns
            ]
            owner.add(table)
            owner.commit()
        w.grant(w.f.first, w.f.second)
        with w.as_viewer() as reader:
            with pytest.raises(HTTPException) as denied:
                require_serving_intent(
                    reader.session, reader.session.get(ModelInferenceRequest, request_id)
                )
            assert denied.value.status_code == 403


@pytest.mark.parametrize("target", ["table_rows", "record"])
def test_pending_current_row_or_column_classification_refuses_saved_model_inputs(
    world, monkeypatch, target
):
    import json

    w = world
    with serving_case(w, monkeypatch, retain_training_source=True) as case:
        with Session(w.owner_engine) as owner:
            rule = {
                "target": target,
                "selector": {"asset_kinds": ["datatable"]},
                "scopes": [
                    {
                        "dimension_id": str(w.f.dimension),
                        "values": {"source": "constant", "values": ["first"]},
                    }
                ],
            }
            if target == "table_rows":
                rule["table_id"] = str(w.table_id)
            else:
                rule["properties"] = ["score"]
            owner.execute(
                text(
                    "INSERT INTO access_rules("
                    "id,project_id,tenant_id,kind,name,definition,watch_kinds) "
                    "VALUES(:id,:project,:tenant,'classification','Pending current model input',"
                    "CAST(:definition AS jsonb),ARRAY['datatable'])"
                ),
                {
                    "id": uuid.uuid4(),
                    "project": w.f.project,
                    "tenant": w.f.tenant,
                    "definition": json.dumps(rule),
                },
            )
            owner.commit()
        with w.as_viewer() as reader:
            with pytest.raises(HTTPException) as denied:
                require_version(reader.session, reader.session.get(ModelVersion, case.version))
            assert denied.value.status_code == 409
