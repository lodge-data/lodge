"""Codex-login credentials belong exclusively to authenticated deployment operators."""

from backend.core.middleware.principal_context import get_access_principal


def codex_access_allowed() -> bool:
    principal = get_access_principal()
    return bool(principal is not None and principal.kind == "user" and principal.system_admin)


def require_codex_access() -> None:
    if not codex_access_allowed():
        raise PermissionError("ChatGPT Codex is available only to system administrators.")
