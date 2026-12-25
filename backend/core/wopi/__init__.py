"""WOPI host implementation — the protocol surface Collabora calls back to.

The browser opens Collabora's ``cool.html`` iframe with a signed
``access_token`` and a ``WOPISrc`` URL that points at this host. From
there Collabora makes server-to-server WOPI calls (CheckFileInfo,
GetFile, PutFile, Lock/Unlock) to render and persist the doc; this
module is everything Lodge needs on its side of that contract.

Three sub-modules:

* :mod:`backend.core.wopi.tokens` — JWT mint and verify for the
  workspace-scoped session token Collabora carries on every call.
* :mod:`backend.core.wopi.locks` — Redis-backed lock store for the
  WOPI Lock / Unlock / RefreshLock / GetLock cycle.
* :mod:`backend.core.wopi.check_file_info` — pure builder for the
  CheckFileInfo response payload.

The HTTP routes that drive these helpers live in
:mod:`backend.api.document_workspaces.wopi`; the session-mint endpoint that the frontend
calls lives in :mod:`backend.api.document_workspaces.edit_sessions`.
"""

from backend.core.wopi.check_file_info import build_check_file_info
from backend.core.wopi.locks import (
    LockConflict,
    WopiLock,
    acquire_lock,
    get_lock,
    get_lock_sync,
    refresh_lock,
    release_lock,
)
from backend.core.wopi.origin import (
    collabora_public_origin,
    public_origin,
    wopi_callback_origin,
)
from backend.core.wopi.tokens import (
    WopiSessionClaims,
    mint_session_token,
    verify_session_token,
)

__all__ = [
    "LockConflict",
    "WopiLock",
    "WopiSessionClaims",
    "acquire_lock",
    "build_check_file_info",
    "collabora_public_origin",
    "get_lock",
    "get_lock_sync",
    "mint_session_token",
    "public_origin",
    "refresh_lock",
    "release_lock",
    "verify_session_token",
    "wopi_callback_origin",
]
