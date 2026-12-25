from __future__ import annotations

import uuid

from backend.core.agent.model_inference_tool import InferModelTool


def _tool() -> InferModelTool:
    return InferModelTool(
        lambda: None,
        uuid.uuid4(),
        user_id=uuid.uuid4(),
        auth_user=object(),
    )


def test_inference_requires_approval_with_concrete_irreversible_preview() -> None:
    deployment_id = uuid.uuid4()
    tool_input = {
        "deployment_id": str(deployment_id),
        "idempotency_key": "agent-turn-7",
        "rows": [{"tenure_months": 12}, {"tenure_months": 24}],
    }
    tool = _tool()

    assert tool.mutation_kind(tool_input) == "model_inference"
    preview = tool.preview(tool_input)
    assert preview.summary == "Run live model inference for 2 rows"
    assert preview.subject == f"model-deployment:{deployment_id}"
    assert ("rows", "2") in preview.details
    assert ("idempotency key", "agent-turn-7") in preview.details
    assert preview.reversible is False
