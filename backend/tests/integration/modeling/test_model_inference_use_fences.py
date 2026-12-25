"""Actual handoff capture linearizes before a waiting classification writer."""

import threading
import time
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.models.modeling.serving import ModelInferenceRequest
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.modeling import inference, serving_intents
from backend.modules.permissions.data_access.contributions import (
    Contribution,
    replace_source_contributions,
)
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.integration.access.test_model_serving_access import _provider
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
from backend.tests.support.model_serving_access import serving_case

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def _admit(w, case, key):
    with w.as_viewer() as reader:
        admission = inference.admit_inference(
            reader.session,
            deployment_id=case.deployment,
            actor_id=uuid.UUID(case.user.user_id),
            idempotency_key=key,
            rows=[{"text": "Complete provider handoff input"}],
        )
        reader.session.commit()
        return admission.request_id


def _restrict(w, case, kind, source, *, enabled):
    with Session(w.owner_engine) as owner:
        required = AccessRequirements(markings=frozenset({w.f.marking}))
        if kind == "schema":
            table = owner.get(DataTable, w.table_id)
            table.columns = [
                {**column, "access_markings": [str(w.f.marking)] if enabled else []}
                if column["name"] == "score"
                else column
                for column in table.columns
            ]
            owner.add(table)
        elif kind == "column_tuple":
            set_rule_properties(
                owner,
                w.f.project,
                AssetKind.DATATABLE,
                w.table_id,
                source,
                {"score": required} if enabled else {},
            )
        else:
            replace_source_contributions(
                owner,
                w.f.project,
                source_kind="direct",
                source_id=source,
                contributions=[Contribution(AssetKind.MODEL, case.model, required)]
                if enabled
                else [],
            )
        owner.commit()


def _saved_floor(w, identity):
    with w.owner_engine.connect() as owner:
        row = owner.execute(
            text(
                "SELECT read_tuples,export_tuples,schema_markings "
                "FROM lodge_private.model_serving_intents "
                "WHERE subject_kind='inference' AND subject_id=:id"
            ),
            {"id": identity},
        ).one()
        return tuple(
            None if value is None else sorted(str(item) for item in value) for value in row
        )


@pytest.mark.parametrize("kind", ["schema", "column_tuple", "model_root"])
def test_capture_commit_precedes_blocked_policy_writer_and_next_actual_use_keeps_new_floor(
    world, monkeypatch, kind
):
    w = world
    with serving_case(
        w, monkeypatch, managed=kind == "model_root", retain_training_source=kind != "model_root"
    ) as case:
        w.grant(w.f.first, w.f.second, w.f.marking)
        provider = _provider(monkeypatch, case)
        first = _admit(w, case, "before-blocked-classification")
        second = _admit(w, case, "later-consumption-of-original-public-admission")
        source = uuid.uuid4()
        started, finished = threading.Event(), threading.Event()
        failures = []
        writer_pid = []
        observed = []
        real_command = serving_intents._command
        thread = None

        def classify():
            try:
                with w.owner_engine.connect() as connection:
                    writer_pid.append(connection.scalar(text("SELECT pg_backend_pid()")))
                    # Keep this backend for an exact wait graph, and run the
                    # ordinary classification transaction on it.
                    with Session(connection) as owner:
                        required = AccessRequirements(markings=frozenset({w.f.marking}))
                        started.set()
                        if kind == "schema":
                            table = owner.get(DataTable, w.table_id)
                            table.columns = [
                                {**column, "access_markings": [str(w.f.marking)]}
                                if column["name"] == "score"
                                else column
                                for column in table.columns
                            ]
                            owner.add(table)
                        elif kind == "column_tuple":
                            set_rule_properties(
                                owner,
                                w.f.project,
                                AssetKind.DATATABLE,
                                w.table_id,
                                source,
                                {"score": required},
                            )
                        else:
                            replace_source_contributions(
                                owner,
                                w.f.project,
                                source_kind="direct",
                                source_id=source,
                                contributions=[Contribution(AssetKind.MODEL, case.model, required)],
                            )
                        owner.flush()
                        connection.commit()
            except BaseException as exc:
                failures.append(exc)
            finally:
                finished.set()

        def capture(session, subject, command, **kwargs):
            nonlocal thread
            if command == "capture_use" and subject.id == first:
                thread = threading.Thread(target=classify)
                thread.start()
                assert started.wait(5)
                until = time.monotonic() + 5
                while time.monotonic() < until:
                    with w.owner_engine.connect() as observer:
                        blockers = observer.scalar(
                            text("SELECT pg_blocking_pids(:pid)"), {"pid": writer_pid[0]}
                        )
                    if blockers:
                        observed.append(blockers)
                        break
                    if finished.is_set():
                        break
                    time.sleep(0.01)
                assert observed and not finished.is_set(), failures
            return real_command(session, subject, command, **kwargs)

        monkeypatch.setattr(serving_intents, "_command", capture)
        try:
            with w.as_viewer():
                assert inference.execute_inference(first).predictions
            assert finished.wait(5) and not failures
            assert thread is not None
            thread.join(5)
            floor = _saved_floor(w, first)
            with w.as_viewer() as reader:
                # Ordinary reads under the later private rule never rewrite an
                # already completed public request's original captured floor.
                assert inference._request_response(
                    reader.session, reader.session.get(ModelInferenceRequest, first)
                ).predictions
            assert _saved_floor(w, first) == floor
            with w.as_viewer():
                assert inference.execute_inference(second).predictions
            assert provider.call_count == 2
            _restrict(w, case, kind, source, enabled=False)
            w.grant(w.f.first, w.f.second)
            with w.as_viewer() as reader:
                assert inference._request_response(
                    reader.session, reader.session.get(ModelInferenceRequest, first)
                ).predictions
                with pytest.raises(HTTPException) as denied:
                    inference._request_response(
                        reader.session, reader.session.get(ModelInferenceRequest, second)
                    )
                assert denied.value.status_code == 403
        finally:
            if thread is not None:
                thread.join(5)
            assert thread is None or not thread.is_alive()
