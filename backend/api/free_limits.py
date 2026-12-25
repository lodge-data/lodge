"""HTTP answers for a Free organization that reached one of its limits.

Refusals raised below the route layer (AI admission at the model call, the
storage cap at the object write) reach the client as the Free plan's 402
(``write_gate.free_limit_detail``), the same body request admission and the
user and project limits answer with.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from backend.core.ops.spend_gate import FREE_AI_SCOPE, TRIAL_AI_SCOPE, SpendLimitExceededError
from backend.modules.metering.write_gate import free_limit_detail
from backend.modules.object_storage.quota import FreeStorageLimitReached


def free_ai_refusal(exc: SpendLimitExceededError) -> JSONResponse | None:
    """The 402 for a Free (or Growth trial) organization out of this month's AI, else None.

    Its own key takes over or an upgrade lifts it, so the body names both pages.
    """
    if exc.refusal.scope not in (FREE_AI_SCOPE, TRIAL_AI_SCOPE):
        return None
    detail = free_limit_detail("ai", trial=exc.refusal.scope == TRIAL_AI_SCOPE)
    return JSONResponse(status_code=402, content={"detail": detail})


def register_free_storage_refusal(app: FastAPI) -> None:
    """Answer a Free (or Growth trial) organization's write past its storage cap with the 402."""

    @app.exception_handler(FreeStorageLimitReached)
    async def _free_storage_limit_reached(
        _request: Request, exc: FreeStorageLimitReached
    ) -> JSONResponse:
        return JSONResponse(
            status_code=402, content={"detail": free_limit_detail("storage", trial=exc.trial)}
        )
