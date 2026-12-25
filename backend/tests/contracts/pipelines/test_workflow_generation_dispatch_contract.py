from __future__ import annotations

import inspect

from backend.core.agent.workflow_automation import generation_core


def test_generated_workflow_verification_is_worker_backed() -> None:
    source = inspect.getsource(generation_core._generate_workflow_in_session)

    assert "advance_immediately=False" in source
    assert "enqueue_managed_pipeline_advance" in source
    assert source.index("session.commit()") < source.index(
        "enqueue_managed_pipeline_advance("
    )
