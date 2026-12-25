"""Original and current model schema markings follow actual prediction property writeback."""

import json
import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.tables.data_tables import DataTable
from backend.modules.modeling import inference, serving_intents
from backend.modules.ontology.operations.authority import run_effect_scope
from backend.modules.ontology.operations.model_inference import _apply_result
from backend.modules.ontology.record_rendering import render_entity
from backend.tests.integration.access.test_model_operation_access import operation_case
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
from backend.tests.integration.modeling.test_model_schema_input_heads import (
    authenticate_training_head,
    replace_authenticated_head,
)
from backend.tests.support.model_serving_access import serving_case

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.fixture
def receiver_errors(world, tmp_path, monkeypatch):
    def capture(context):
        (tmp_path / "complete-serving-receiver-error.txt").write_text(
            str(context.original_exception)
        )

    event.listen(world.engine, "handle_error", capture)
    actual = serving_intents._command

    def complete_floor_capture(session, subject, command, *, data=None, **kwargs):
        if command == "protect":
            ids = {
                uuid.UUID(value)
                for name in ("read_tuples", "export_tuples")
                for value in data[name]
                if value is not None
            }
            with Session(world.owner_engine) as owner:
                known = (
                    owner.execute(
                        text(
                            "SELECT id FROM access_tuples WHERE project_id=:project "
                            "AND id=ANY(CAST(:ids AS uuid[]))"
                        ),
                        {"project": world.f.project, "ids": list(ids)},
                    )
                    .scalars()
                    .all()
                )
            (tmp_path / "complete-protect-floor-data.json").write_text(
                json.dumps({"data": data, "known_tuple_ids": known}, default=str, indent=2)
            )
        return actual(session, subject, command, data=data, **kwargs)

    monkeypatch.setattr(serving_intents, "_command", complete_floor_capture)
    yield
    event.remove(world.engine, "handle_error", capture)


def _column_marking(world, *, enabled):
    with Session(world.owner_engine) as owner:
        table = owner.get(DataTable, world.table_id)
        table.columns = [
            {**column, "access_markings": [str(world.f.marking)] if enabled else []}
            if column["name"] == "score"
            else column
            for column in table.columns
        ]
        owner.add(table)
        owner.commit()


@pytest.mark.parametrize("capture", ["admission", "execution", "protection"])
@pytest.mark.parametrize("changed_head", [False, True])
def test_actual_prediction_writeback_keeps_original_and_current_schema_floor(
    world, monkeypatch, capture, changed_head, receiver_errors
):
    rule = authenticate_training_head(world, monkeypatch) if changed_head else None
    with (
        serving_case(world, monkeypatch, retain_training_source=True) as case,
        operation_case(world, case) as ids,
    ):
        run_id, target_id, type_id = ids
        if changed_head:
            replace_authenticated_head(world, monkeypatch, case, rule)
        _provider(monkeypatch, case)
        if capture == "admission":
            _column_marking(world, enabled=True)
        world.grant(world.f.first, world.f.second, world.f.marking)
        request_id = _admit(
            world,
            case,
            key=f"ontology-operation:{run_id}",
            operation_run_id=run_id,
            targets=[
                {
                    "asset_kind": "entity",
                    "asset_id": str(target_id),
                    "properties": ["model_decision"],
                }
            ],
        )
        if capture == "admission":
            _column_marking(world, enabled=False)
        elif capture == "execution":
            _column_marking(world, enabled=True)
        with world.as_viewer():
            response = inference.execute_inference(request_id)
        if capture == "execution":
            _column_marking(world, enabled=False)
        elif capture == "protection":
            _column_marking(world, enabled=True)
        with world.as_viewer() as reader:
            run = reader.session.get(OntologyOperationRun, run_id)
            run.result = {**run.result, "inference_request_id": str(request_id)}
            target = reader.session.get(Entity, target_id)
            with run_effect_scope(reader.session, run):
                _apply_result(
                    reader.session,
                    run=run,
                    target=target,
                    response=response,
                    operation_type=reader.session.get(OntologyOperationTypeDefinition, type_id),
                )
            reader.session.commit()
            assert render_entity(reader.session, target)["properties"]["model_decision"] == (
                "Original protected score 10"
            )
        with Session(world.owner_engine) as owner:
            markings = (
                owner.execute(
                    text(
                        "SELECT t.markings FROM access_requirement_contributions c "
                        "JOIN access_tuples t ON t.id=c.tuple_id AND t.project_id=c.project_id "
                        "WHERE c.project_id=:project AND c.source_id=:request "
                        "AND c.property_name='model_decision'"
                    ),
                    {"project": world.f.project, "request": request_id},
                )
                .scalars()
                .all()
            )
            assert markings and all(
                uuid.UUID(str(world.f.marking)) in values for values in markings
            )
        _column_marking(world, enabled=False)
        world.grant(world.f.first, world.f.second)
        with world.as_viewer() as reader:
            rendered = render_entity(reader.session, reader.session.get(Entity, target_id))
            assert rendered["properties"] == {"observed_value": 42.5}
