"""Integration tests for OpenLineage run-event construction."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from backend.modules.interop import (
    EVENT_TYPE_ABORT,
    EVENT_TYPE_COMPLETE,
    EVENT_TYPE_FAIL,
    EVENT_TYPE_START,
    build_run_event,
    job_namespace,
)
from backend.modules.interop.openlineage import SCHEMA_URL, InvalidEventTypeError
from backend.tests.integration.apps.openlineage_test_helpers import settings_for_test

pytestmark = pytest.mark.integration


class TestBuildRunEvent:
    def test_required_fields_present(self) -> None:
        cfg = settings_for_test()
        event = build_run_event(
            event_type=EVENT_TYPE_COMPLETE,
            run_id=uuid.UUID("11111111-1111-1111-1111-111111111111"),
            job_name="materialize.entity",
            tenant_id=None,
            output_asset_kind="entity",
            output_asset_id=uuid.UUID("22222222-2222-2222-2222-222222222222"),
            settings=cfg,
        )
        # Spec-required fields.
        for key in (
            "eventType",
            "eventTime",
            "producer",
            "schemaURL",
            "run",
            "job",
            "inputs",
            "outputs",
        ):
            assert key in event
        assert event["schemaURL"] == SCHEMA_URL
        assert event["eventType"] == "COMPLETE"
        assert event["run"]["runId"] == "11111111-1111-1111-1111-111111111111"
        assert event["job"] == {
            "namespace": "lodge.test.platform",
            "name": "materialize.entity",
        }
        assert event["outputs"] == [
            {
                "namespace": "lodge.test.platform",
                "name": "entity/22222222-2222-2222-2222-222222222222",
            }
        ]
        assert event["inputs"] == []

    def test_event_time_iso_utc(self) -> None:
        cfg = settings_for_test()
        when = datetime(2026, 4, 28, 12, 0, 0, tzinfo=timezone.utc)
        event = build_run_event(
            event_type=EVENT_TYPE_COMPLETE,
            run_id=uuid.uuid4(),
            job_name="m",
            tenant_id=None,
            event_time=when,
            settings=cfg,
        )
        # Spec mandates ISO 8601 with timezone designator.
        assert event["eventTime"].endswith("Z")
        assert "T" in event["eventTime"]

    def test_naive_datetime_treated_as_utc(self) -> None:
        cfg = settings_for_test()
        naive = datetime(2026, 4, 28, 12, 0, 0)  # tz-naive
        event = build_run_event(
            event_type=EVENT_TYPE_COMPLETE,
            run_id=uuid.uuid4(),
            job_name="m",
            tenant_id=None,
            event_time=naive,
            settings=cfg,
        )
        # Tz-naive input is coerced to UTC, NOT silently
        # dropped — preserves the operator's intent.
        assert event["eventTime"] == "2026-04-28T12:00:00Z"

    def test_per_tenant_namespace(self) -> None:
        cfg = settings_for_test(namespace="lodge.acme")
        tenant = uuid.UUID("33333333-3333-3333-3333-333333333333")
        event = build_run_event(
            event_type=EVENT_TYPE_COMPLETE,
            run_id=uuid.uuid4(),
            job_name="m",
            tenant_id=tenant,
            output_asset_kind="entity",
            output_asset_id=uuid.uuid4(),
            settings=cfg,
        )
        # Per-tenant suffix lets a shared collector disambiguate
        # multiple Lodge deployments.
        assert event["job"]["namespace"] == (f"lodge.acme.{tenant}")

    def test_inputs_carried(self) -> None:
        cfg = settings_for_test()
        event = build_run_event(
            event_type=EVENT_TYPE_COMPLETE,
            run_id=uuid.uuid4(),
            job_name="m",
            tenant_id=None,
            output_asset_kind="entity",
            output_asset_id=uuid.UUID("44444444-4444-4444-4444-444444444444"),
            input_assets=[
                ("document", uuid.UUID("55555555-5555-5555-5555-555555555555")),
                ("datatable", uuid.UUID("66666666-6666-6666-6666-666666666666")),
            ],
            settings=cfg,
        )
        assert len(event["inputs"]) == 2
        assert event["inputs"][0]["name"].startswith("document/")
        assert event["inputs"][1]["name"].startswith("datatable/")

    def test_unknown_event_type_rejected(self) -> None:
        with pytest.raises(InvalidEventTypeError):
            build_run_event(
                event_type="START_RUN",  # Not in the spec.
                run_id=uuid.uuid4(),
                job_name="m",
                tenant_id=None,
                settings=settings_for_test(),
            )

    def test_all_spec_event_types_accepted(self) -> None:
        cfg = settings_for_test()
        for et in (
            EVENT_TYPE_START,
            EVENT_TYPE_COMPLETE,
            EVENT_TYPE_ABORT,
            EVENT_TYPE_FAIL,
        ):
            event = build_run_event(
                event_type=et,
                run_id=uuid.uuid4(),
                job_name="m",
                tenant_id=None,
                settings=cfg,
            )
            assert event["eventType"] == et


class TestJobNamespace:
    def test_null_tenant_uses_platform(self) -> None:
        assert job_namespace(None, base="x") == "x.platform"

    def test_tenant_uses_uuid_suffix(self) -> None:
        t = uuid.uuid4()
        assert job_namespace(t, base="x") == f"x.{t}"
