"""Model tasks kept out of the central scheduler registry."""

from __future__ import annotations

from datetime import timedelta

from backend.core.ops.scheduled_tasks.base import PeriodicTask


def modeling_tasks() -> list[PeriodicTask]:
    from backend.core.ops.tasks.modeling.input_evidence import (
        run_scheduled_model_input_evidence,
    )

    return [
        PeriodicTask(
            name="model_input_evidence_2m",
            description=(
                "Derive model run input evidence for changed input tables, so opening a "
                "model's history reads stored evidence instead of rescanning every run"
            ),
            cron="*/2 * * * *",
            handler=run_scheduled_model_input_evidence,
            # Row scans take seconds per run; never hold the shared scheduler tick.
            runs_on_worker=True,
            running_timeout=timedelta(minutes=15),
        ),
    ]


__all__ = ["modeling_tasks"]
