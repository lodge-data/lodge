"""Resource controls remain available without disclosing protected model errors."""

from fastapi import HTTPException

from backend.modules.modeling.serving_contracts import ModelDeploymentRead
from backend.modules.modeling.serving_intents import require_serving_intent


def deployment_read(session, deployment) -> ModelDeploymentRead:
    result = ModelDeploymentRead.model_validate(deployment)
    try:
        require_serving_intent(session, deployment)
    except HTTPException as exc:
        if exc.status_code not in {403, 404, 409}:
            raise
        result.progress = {
            "message": "Original model inputs are unavailable",
            "content_withheld": True,
        }
        result.terminal_error_code = "model_content_unavailable"
        result.terminal_error_message = None
    return result
