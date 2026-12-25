"""Tests for domain-level Prometheus metrics."""

from __future__ import annotations

import pytest
from prometheus_client import REGISTRY

from backend.core.connectors.runtime import SyncResult
from backend.core.observability.domain_metrics import (
    observe_connector_sync,
    observe_connector_sync_error,
    observe_domain_event,
    observe_scheduled_task,
)

pytestmark = pytest.mark.unit


def _sample_value(name: str, labels: dict[str, str]) -> float:
    """Read the current value of a labelled metric.

    ``REGISTRY.get_sample_value`` returns ``None`` when the label
    combination has never been observed — normalize to 0.0 so tests
    can assert relative increments without special-casing first-run.
    """
    value = REGISTRY.get_sample_value(name, labels)
    return 0.0 if value is None else value


class TestObserveDomainEvent:
    def test_increments_counter_for_verb(self) -> None:
        before = _sample_value(
            "lodge_domain_events_dispatched_total",
            {"verb": "test.metric.probe"},
        )
        observe_domain_event("test.metric.probe")
        after = _sample_value(
            "lodge_domain_events_dispatched_total",
            {"verb": "test.metric.probe"},
        )
        assert after == before + 1.0

    def test_distinct_verbs_dont_cross_contaminate(self) -> None:
        """Each verb is its own label — one verb's count does not
        bleed into another's bucket."""
        observe_domain_event("test.verb.alpha")
        before_beta = _sample_value(
            "lodge_domain_events_dispatched_total",
            {"verb": "test.verb.beta"},
        )
        observe_domain_event("test.verb.alpha")
        observe_domain_event("test.verb.alpha")
        after_beta = _sample_value(
            "lodge_domain_events_dispatched_total",
            {"verb": "test.verb.beta"},
        )
        assert after_beta == before_beta


class TestObserveScheduledTask:
    def test_success_outcome_increments_success_bucket(self) -> None:
        before = _sample_value(
            "lodge_scheduled_task_runs_total",
            {"task_name": "test_probe_success", "outcome": "success"},
        )
        observe_scheduled_task("test_probe_success", outcome="success", duration_seconds=0.25)
        after = _sample_value(
            "lodge_scheduled_task_runs_total",
            {"task_name": "test_probe_success", "outcome": "success"},
        )
        assert after == before + 1.0

    def test_failure_outcome_lands_in_failure_bucket_only(self) -> None:
        before_success = _sample_value(
            "lodge_scheduled_task_runs_total",
            {"task_name": "test_probe_fail", "outcome": "success"},
        )
        observe_scheduled_task("test_probe_fail", outcome="failure", duration_seconds=0.1)
        after_success = _sample_value(
            "lodge_scheduled_task_runs_total",
            {"task_name": "test_probe_fail", "outcome": "success"},
        )
        after_failure = _sample_value(
            "lodge_scheduled_task_runs_total",
            {"task_name": "test_probe_fail", "outcome": "failure"},
        )
        assert after_success == before_success  # unchanged
        assert after_failure >= 1.0

    def test_histogram_observes_duration(self) -> None:
        """Histogram exposes ``_sum`` + ``_count`` child metrics; one
        call to ``observe`` bumps count by 1 and sum by the duration."""
        count_before = _sample_value(
            "lodge_scheduled_task_duration_seconds_count",
            {"task_name": "test_probe_duration"},
        )
        sum_before = _sample_value(
            "lodge_scheduled_task_duration_seconds_sum",
            {"task_name": "test_probe_duration"},
        )
        observe_scheduled_task("test_probe_duration", outcome="success", duration_seconds=2.5)
        count_after = _sample_value(
            "lodge_scheduled_task_duration_seconds_count",
            {"task_name": "test_probe_duration"},
        )
        sum_after = _sample_value(
            "lodge_scheduled_task_duration_seconds_sum",
            {"task_name": "test_probe_duration"},
        )
        assert count_after == count_before + 1.0
        # Float-tolerant: observe() accumulates, no timing noise at the
        # unit-test level so exact equality is safe here.
        assert sum_after == pytest.approx(sum_before + 2.5)

    def test_none_duration_skips_histogram_but_still_counts(self) -> None:
        """Some call sites (e.g. lock-acquisition failure before the
        handler ran) can't report duration. The counter still
        increments so ops can see the attempt."""
        count_before = _sample_value(
            "lodge_scheduled_task_duration_seconds_count",
            {"task_name": "test_probe_no_duration"},
        )
        counter_before = _sample_value(
            "lodge_scheduled_task_runs_total",
            {"task_name": "test_probe_no_duration", "outcome": "success"},
        )
        observe_scheduled_task("test_probe_no_duration", outcome="success", duration_seconds=None)
        count_after = _sample_value(
            "lodge_scheduled_task_duration_seconds_count",
            {"task_name": "test_probe_no_duration"},
        )
        counter_after = _sample_value(
            "lodge_scheduled_task_runs_total",
            {"task_name": "test_probe_no_duration", "outcome": "success"},
        )
        assert count_after == count_before
        assert counter_after == counter_before + 1.0


class TestObserveConnectorSync:
    def test_records_run_duration_category_counts_and_skipped_bytes(self) -> None:
        result = SyncResult(
            processed=3,
            skipped=2,
            skipped_bytes=128,
            failed=1,
            per_category={
                "documents": {"processed": 3, "skipped": 1, "failed": 0},
                "images": {"processed": 0, "skipped": 1, "failed": 1},
            },
            skipped_bytes_by_category_reason={
                "documents": {"unchanged": 64},
                "images": {"category_off": 64},
            },
        )
        runs_before = _sample_value(
            "lodge_connector_sync_runs_total",
            {"connector_type": "test_drive", "outcome": "partial_failure"},
        )
        skipped_bytes_before = _sample_value(
            "lodge_connector_sync_skipped_bytes_total",
            {
                "connector_type": "test_drive",
                "category": "documents",
                "reason": "unchanged",
            },
        )

        observe_connector_sync(
            "test_drive",
            outcome="partial_failure",
            duration_seconds=1.25,
            result=result,
        )

        runs_after = _sample_value(
            "lodge_connector_sync_runs_total",
            {"connector_type": "test_drive", "outcome": "partial_failure"},
        )
        processed_after = _sample_value(
            "lodge_connector_sync_files_total",
            {
                "connector_type": "test_drive",
                "category": "documents",
                "outcome": "processed",
            },
        )
        skipped_bytes_after = _sample_value(
            "lodge_connector_sync_skipped_bytes_total",
            {
                "connector_type": "test_drive",
                "category": "documents",
                "reason": "unchanged",
            },
        )
        duration_count_after = _sample_value(
            "lodge_connector_sync_duration_seconds_count",
            {"connector_type": "test_drive", "outcome": "partial_failure"},
        )
        assert runs_after == runs_before + 1.0
        assert processed_after >= 3.0
        assert skipped_bytes_after == skipped_bytes_before + 64.0
        assert duration_count_after >= 1.0

    def test_records_top_level_error_classification(self) -> None:
        before = _sample_value(
            "lodge_connector_sync_errors_total",
            {
                "connector_type": "test_drive",
                "error_kind": "auth_revoked",
                "terminal": "true",
            },
        )
        observe_connector_sync_error(
            "test_drive",
            error_kind="auth_revoked",
            terminal=True,
            duration_seconds=0.5,
        )
        after = _sample_value(
            "lodge_connector_sync_errors_total",
            {
                "connector_type": "test_drive",
                "error_kind": "auth_revoked",
                "terminal": "true",
            },
        )
        run_after = _sample_value(
            "lodge_connector_sync_runs_total",
            {"connector_type": "test_drive", "outcome": "error"},
        )
        assert after == before + 1.0
        assert run_after >= 1.0


class TestEventBusIntegration:
    def test_publish_increments_counter(self) -> None:
        """End-to-end: calling ``publish()`` from the bus increments
        the domain-events counter. Regression guard for the hook
        being silently removed from bus.py.

        Stable verb (not a per-run UUID) so repeated test sessions
        don't accumulate unbounded label cardinality in the
        process-global REGISTRY — the same risk operators have to
        avoid in production call sites."""
        from backend.models.events.domain_events import DomainEvent
        from backend.modules.events.bus import publish

        verb = "test.bus.integration.probe"
        before = _sample_value("lodge_domain_events_dispatched_total", {"verb": verb})
        publish(
            DomainEvent(
                verb=verb,
                actor_id=None,
                tenant_id=None,
                project_id=None,
                asset_kind=None,
                asset_id=None,
                payload={},
            )
        )
        after = _sample_value("lodge_domain_events_dispatched_total", {"verb": verb})
        assert after == before + 1.0


class TestExposition:
    def test_prometheus_text_format_includes_custom_metrics(self) -> None:
        """``generate_latest`` is the exporter's text-format entry
        point — the instrumentator uses the same call. After firing
        each hook once, the exposition payload must name every
        custom metric so Prometheus scraping actually sees them."""
        from prometheus_client import generate_latest

        observe_domain_event("test.exposition.probe")
        observe_scheduled_task("test_exposition_probe", outcome="success", duration_seconds=0.1)
        observe_connector_sync(
            "test_exposition_drive",
            outcome="success",
            duration_seconds=0.1,
            result=SyncResult(),
        )
        text = generate_latest(REGISTRY).decode("utf-8")
        assert "lodge_domain_events_dispatched_total" in text
        assert "lodge_scheduled_task_runs_total" in text
        assert "lodge_scheduled_task_duration_seconds" in text
        assert "lodge_connector_sync_runs_total" in text
        assert "lodge_connector_sync_duration_seconds" in text
