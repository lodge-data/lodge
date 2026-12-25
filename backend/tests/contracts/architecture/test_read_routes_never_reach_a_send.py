"""A GET route must never be able to deliver an email.

This is the contract a real incident bought. The approval email preview
(``GET /operation-runs/{run_id}/email-preview``) called the send adapter and
relied on an ambient scope to stop it short of delivering. When that scope
stopped meaning what the call site assumed, the call kept compiling and the
preview delivered for real -- so opening the pending-approval queue sent every
outreach draft in it, to real recipients, with no approval and no way to take it
back. The frontend fetches the preview on every review card mount, so the blast
radius was the whole queue.

Nothing failed loudly, because there is nothing loud about a function call that
still resolves. So the guard is structural rather than a mode to be in: from a
read handler, no chain of calls may arrive at delivery. A route that only shows
must not be able to send, whatever any ambient state says. Read routes show;
writes send.

Reachability is followed through same-module helpers, since that is how a route
reaches anything, and the delivery set names both the provider calls and the
operation adapters that wrap them -- ``_execute_email_adapter`` is what the
preview actually called, one module away, and is the name this must catch.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

pytestmark = pytest.mark.contract

_ROOT = pathlib.Path(__file__).resolve().parents[4]
_API_TREE = _ROOT / "backend" / "api"

#: Every name that delivers, or dispatches to something that delivers. Listed
#: individually rather than matched as ``send_*`` so a new transport has to be
#: added here deliberately, by someone who read this file.
_DELIVERS = frozenset(
    {
        "_execute_email_adapter",
        "execute_adapter",
        "send_gmail_email",
        "send_personal_email",
        "send_resend_email",
        "send_smtp_email",
        "send_tenant_email",
        "send_tenant_smtp_email",
        "send_user_or_tenant_email",
    }
)

#: Decorators that serve a request without promising to change anything.
_READ_METHODS = frozenset({"get", "head", "options"})

_FuncDef = (ast.FunctionDef, ast.AsyncFunctionDef)


def _is_read_route(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(target, ast.Attribute) and target.attr in _READ_METHODS:
            return True
    return False


def _callees(node: ast.AST) -> set[str]:
    """Every callee name in a subtree, called plainly or as an attribute."""
    names: set[str] = set()
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        if isinstance(child.func, ast.Name):
            names.add(child.func.id)
        elif isinstance(child.func, ast.Attribute):
            names.add(child.func.attr)
    return names


def _reaches_delivery(entry: str, calls: dict[str, set[str]]) -> str | None:
    """The delivering name reachable from ``entry`` through same-module calls."""
    seen: set[str] = set()
    pending = [entry]
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        for callee in calls.get(current, set()):
            if callee in _DELIVERS:
                return callee
            pending.append(callee)
    return None


def test_no_read_route_can_reach_an_email_send() -> None:
    offenders: list[str] = []
    for path in sorted(_API_TREE.rglob("*.py")):
        rel = path.relative_to(_ROOT).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):  # pragma: no cover
            continue
        functions = [node for node in ast.walk(tree) if isinstance(node, _FuncDef)]
        calls = {node.name: _callees(node) for node in functions}
        for node in functions:
            if not _is_read_route(node):
                continue
            delivered = _reaches_delivery(node.name, calls)
            if delivered is not None:
                offenders.append(f"{rel}:{node.lineno} {node.name} reaches {delivered}")

    assert not offenders, (
        "A read route can reach an email send. A GET handler that delivers "
        "turns opening a page into sending it, and mail cannot be recalled. "
        "Resolve what would be sent instead -- "
        "backend/modules/ontology/operations/email_payload.py for the payload, "
        "resolve_email_route for the sender -- and leave delivery to the "
        "mutation route. Offenders: " + "; ".join(offenders)
    )
