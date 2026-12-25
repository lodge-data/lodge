"""Error and audit boundary for exact-key marking operations."""

import uuid
from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.api.admin_access.common import audit, translate
from backend.core.auth.base import AuthUser
from backend.core.project_branches.namespace import assert_main_branch_external_mutation
from backend.modules.permissions.data_access.rule_store import RuleError

T = TypeVar("T")


def read_result(call: Callable[[], T]) -> T:
    try:
        return call()
    except (PermissionError, RuleError, DBAPIError) as exc:
        if isinstance(exc, DBAPIError) and getattr(exc.orig, "pgcode", None) == "22023":
            raise HTTPException(status_code=400, detail="Invalid marking configuration") from exc
        raise translate(exc) from exc


def changed_result(
    session: Session,
    user: AuthUser,
    action: str,
    target: uuid.UUID,
    details: dict[str, Any],
    call: Callable[[], T],
) -> T:
    assert_main_branch_external_mutation("Marking administration")
    result = read_result(call)
    audit(session, user, f"access.marking.{action}", "access_key", target, details)
    session.commit()
    if action in {"assigned", "removed"} or (isinstance(result, dict) and result.get("work_id")):
        from backend.workers.access_governance import kick_access_governance

        kick_access_governance()
    return result
