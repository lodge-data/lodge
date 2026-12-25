"""Authenticate a self-hosted model runner by its bearer token.

Runner routes take this dependency and nothing else: no user session, API key,
tenant header, or branch header is read or trusted. The token resolves to one
enabled runner, and the runner's tenant becomes the request's tenant scope.
"""

from __future__ import annotations

import re
from datetime import timedelta

from fastapi import HTTPException, Request, status
from starlette.concurrency import run_in_threadpool

from backend.core.db.session import get_control_session
from backend.core.middleware.resource_metering import admit_request
from backend.core.middleware.tenant_context import set_request_tenant_id
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.base import utcnow
from backend.modules.modeling.runner_protocol import RunnerIdentity
from backend.modules.modeling.runner_registry import authenticate_runner_token

_BEARER = re.compile(r"^Bearer ([^\s]+)$")
#: Presence is recorded at most this often so polling does not write every request.
_PRESENCE_RESOLUTION = timedelta(seconds=10)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=(
            "Unknown or disabled runner token. Send the token shown when the runner was "
            "registered in the Authorization header, after the word Bearer."
        ),
        headers={"WWW-Authenticate": "Bearer"},
    )


async def authenticated_runner(request: Request) -> RunnerIdentity:
    def _authenticate(token: str) -> RunnerIdentity:
        with get_control_session() as session:
            runner = authenticate_runner_token(session, token)
            if runner is None:
                raise _unauthorized()
            now = utcnow()
            if runner.last_seen_at is None or now - runner.last_seen_at >= _PRESENCE_RESOLUTION:
                runner.last_seen_at = now
                session.add(runner)
                session.commit()
            return RunnerIdentity(
                id=runner.id,
                tenant_id=runner.tenant_id,
                name=runner.name,
                labels=tuple(runner.labels),
                last_seen_version=runner.last_seen_version,
            )

    match = _BEARER.match(request.headers.get("authorization", ""))
    if match is None or current_project_branch_id() is not None:
        raise _unauthorized()
    principal = await run_in_threadpool(_authenticate, match.group(1))
    set_request_tenant_id(request, principal.tenant_id)
    await admit_request(request)
    return principal


__all__ = ["authenticated_runner"]
