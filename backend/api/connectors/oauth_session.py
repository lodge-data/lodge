"""The signed browser-session state of one provider sign-in, and the ways back to Lodge."""

import uuid
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import Request
from fastapi.responses import RedirectResponse, Response

from backend.api.connectors.oauth_account_state import DECLINED_FLAGS, STATE_KEY
from backend.api.connectors.oauth_responses import (
    _frontend_redirect_target,
    _is_safe_relative_path,
)

S_STATE = "oauth_state"
S_CODE_VERIFIER = "oauth_code_verifier"
S_PROJECT_ID = "oauth_project_id"
S_USER_ID = "oauth_user_id"
S_CONNECTOR_TYPE = "oauth_connector_type"
S_NEXT = "oauth_next"
S_ACCOUNT_ID = "oauth_account_id"
S_PIPELINE_DEFINITION_ID = "oauth_pipeline_definition_id"
S_PIPELINE_NODE_KEY = "oauth_pipeline_node_key"
S_STARTED_AT = "oauth_started_at"
S_SETUP_ONLY = "oauth_setup_only"

#: Set on the return path when the person cancels signing in again at the provider.
SIGNIN_PARAM = "signin"


def clear_signin(request: Request) -> None:
    for key in (
        S_STARTED_AT,
        S_SETUP_ONLY,
        STATE_KEY,
        "oauth_switch_to",
        S_NEXT,
        S_ACCOUNT_ID,
        S_STATE,
        S_CODE_VERIFIER,
        S_PROJECT_ID,
        S_USER_ID,
        S_CONNECTOR_TYPE,
        S_PIPELINE_DEFINITION_ID,
        S_PIPELINE_NODE_KEY,
    ):
        request.session.pop(key, None)


def with_query(path: str, **params: str) -> str:
    """``path`` with ``params`` set in its query, keeping what it already carries."""
    parts = urlsplit(path)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update(params)
    return urlunsplit(("", "", parts.path, urlencode(query), parts.fragment))


def upgrade_declined(request: Request) -> Response:
    """Back to the login in Connections, saying which edit permission Google did not grant."""
    flag = DECLINED_FLAGS[request.session[STATE_KEY]["upgrade"]]
    path = with_query(
        f"/projects/{request.session[S_PROJECT_ID]}/connections",
        connection_account=str(request.session[S_ACCOUNT_ID]),
        **{flag: "declined"},
    )
    clear_signin(request)
    return RedirectResponse(_frontend_redirect_target(path), status_code=302)


#: Query parameter naming the runs a sign-in again started, each with the
#: connections it syncs: ``run:connection.connection,run:connection``.
RUNS_PARAM = "runs"


def signed_in_again(next_path: str, started: dict[uuid.UUID, list[uuid.UUID]]) -> str:
    """Where a completed sign-in again returns: ``next_path`` saying it worked
    and which runs are syncing which connections, so the page can follow them."""
    params = {SIGNIN_PARAM: "done"}
    if started:
        params[RUNS_PARAM] = ",".join(
            f"{run_id}:{'.'.join(str(connector) for connector in connectors)}"
            for run_id, connectors in started.items()
        )
    return with_query(next_path, **params)


def cancelled_resignin(request: Request) -> Response | None:
    """Back to where signing in again started, when the person cancelled at the provider.

    Only a full-page sign-in again of an existing login returns this way. A
    first sign-in runs in a popup that reports its own outcome, so it gets None.
    """
    state = request.session.get(STATE_KEY) or {}
    if not state.get("reconnect") or request.session.get(S_SETUP_ONLY):
        return None
    raw_next = request.session.get(S_NEXT)
    next_path = raw_next if _is_safe_relative_path(raw_next) else None
    path = with_query(
        next_path or f"/projects/{request.session[S_PROJECT_ID]}/connections",
        **{SIGNIN_PARAM: "cancelled"},
    )
    clear_signin(request)
    return RedirectResponse(_frontend_redirect_target(path), status_code=302)
