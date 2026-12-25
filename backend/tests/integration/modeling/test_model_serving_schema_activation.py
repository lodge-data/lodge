"""Actual preparation accepts only the exact legacy wire until strict serving activation."""

import pytest
from fastapi import HTTPException
from sqlalchemy import DDL, text
from sqlmodel import Session

from backend.migrations.model_serving_schema_custody import (
    _COMPAT_CLOSE,
    _COMPAT_OPEN,
    serving_schema_definition,
)
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling import serving_intents
from backend.modules.modeling.serving_intents import require_serving_intent
from backend.tests.integration.access.test_model_operation_access import operation_case
from backend.tests.integration.access.test_model_serving_access import _admit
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
from backend.tests.support.isolated_reader_fixtures import db_session as db_session
from backend.tests.support.isolated_reader_fixtures import engine as engine
from backend.tests.support.isolated_reader_fixtures import owner_engine as owner_engine
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)
from backend.tests.support.model_serving_access import serving_case

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]

_DEFINITION = (
    "SELECT pg_get_functiondef('public.lodge_model_serving_intent(text,text,text)'::regprocedure)"
)


def _prepared(active: str) -> str:
    """Today's receiver with the compatibility branch revision 0754a gives it.

    Later revisions edit other parts of the function and refuse to be rolled back, so
    the shipped branch is put back around the same strict check it guards there.
    """
    strict = serving_schema_definition("prepared").split(_COMPAT_OPEN)[1].split(_COMPAT_CLOSE)[0]
    assert active.count(strict) == 1
    return active.replace(strict, _COMPAT_OPEN + strict + _COMPAT_CLOSE)


@pytest.mark.parametrize("retained_table", [True, False])
def test_actual_schema_activation_preserves_exact_prep_compatibility_then_closes_legacy_wire(
    world, monkeypatch, retained_table
):
    with (
        serving_case(
            world, monkeypatch, managed=not retained_table, retain_training_source=retained_table
        ) as case,
        operation_case(world, case) as ids,
    ):
        run_id, target_id, _ = ids
        actual_command = serving_intents._command

        def old_register(session, subject, action, *, data=None, **kwargs):
            if action == "register":
                data = {
                    key: value
                    for key, value in data.items()
                    if key not in {"schema_markings", "has_schema_inputs"}
                }
            return actual_command(session, subject, action, data=data, **kwargs)

        with world.owner_engine.begin() as connection:
            active = connection.scalar(text(_DEFINITION))
            connection.execute(DDL(_prepared(active).replace("%", "%%")))
        with monkeypatch.context() as legacy:
            legacy.setattr(serving_intents, "_command", old_register)
            legacy_id = _admit(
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
        verified_id = _admit(world, case, key="verified-empty-schema")
        with Session(world.owner_engine) as owner:
            rows = dict(
                owner.execute(
                    text(
                        "SELECT subject_id,schema_markings "
                        "FROM lodge_private.model_serving_intents "
                        "WHERE subject_kind='inference' AND subject_id IN (:old,:new)"
                    ),
                    {"old": legacy_id, "new": verified_id},
                ).all()
            )
            assert rows[legacy_id] is None and rows[verified_id] == []
        with world.as_viewer() as reader:
            legacy_request = reader.session.get(ModelInferenceRequest, legacy_id)
            assert (
                actual_command(reader.session, legacy_request, "require")["schema_markings"] == []
            )
            actual_command(
                reader.session,
                legacy_request,
                "protect",
                data={"read_tuples": [], "export_tuples": []},
            )
            reader.session.commit()
        with world.as_viewer() as reader:
            verified = reader.session.get(ModelInferenceRequest, verified_id)
            for action, data in (
                ("require", None),
                ("protect", {"read_tuples": [], "export_tuples": []}),
            ):
                with pytest.raises(HTTPException) as denied:
                    actual_command(reader.session, verified, action, data=data)
                assert denied.value.status_code == 409
        with world.owner_engine.begin() as connection:
            connection.execute(DDL(active.replace("%", "%%")))
        with world.as_viewer() as reader:
            legacy_request = reader.session.get(ModelInferenceRequest, legacy_id)
            for action, data in (
                ("require", None),
                ("protect", {"read_tuples": [], "export_tuples": []}),
            ):
                with pytest.raises(HTTPException) as denied:
                    actual_command(reader.session, legacy_request, action, data=data)
                assert denied.value.status_code == 409
            if retained_table:
                with pytest.raises(HTTPException) as denied:
                    require_serving_intent(reader.session, legacy_request)
                assert denied.value.status_code == 409
            else:
                assert (
                    require_serving_intent(reader.session, legacy_request)["has_schema_inputs"]
                    is False
                )
            require_serving_intent(
                reader.session, reader.session.get(ModelInferenceRequest, verified_id)
            )
