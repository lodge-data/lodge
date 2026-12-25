"""Carry the managed-pipeline run a queue message works for across the broker.

Enqueue stamps the run executing in the current message onto every message it
sends, unless the sender named a run itself (the run's own advance messages
do). Processing pins that run for the message's lifetime, so the metering
admissions made meanwhile record it (``backend/modules/metering/
pipeline_run_attribution.py``). Must run before ``ResourceMeteringMiddleware``,
which admits the attempt in its own ``before_process_message``.
"""

from __future__ import annotations

from typing import Any

import dramatiq

from backend.modules.metering.pipeline_run_attribution import (
    PIPELINE_RUN_KEY,
    current_pipeline_run_id,
    parse_pipeline_run_id,
    set_current_pipeline_run_id,
)


class PipelineRunAttributionMiddleware(dramatiq.Middleware):
    option_name = PIPELINE_RUN_KEY

    def before_enqueue(self, broker: Any, message: Any, delay: Any) -> None:
        if self.option_name in message.options:
            return
        run_id = current_pipeline_run_id()
        if run_id is not None:
            message.options[self.option_name] = str(run_id)

    def before_process_message(self, broker: Any, message: Any) -> None:
        # Worker threads are long-lived: always overwrite what the previous
        # message left, even when this one names no run.
        set_current_pipeline_run_id(parse_pipeline_run_id(message.options.get(self.option_name)))

    def after_process_message(
        self, broker: Any, message: Any, *, result: Any = None, exception: Any = None
    ) -> None:
        set_current_pipeline_run_id(None)

    def after_skip_message(self, broker: Any, message: Any) -> None:
        set_current_pipeline_run_id(None)
