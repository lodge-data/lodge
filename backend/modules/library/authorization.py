"""Bind an admitted Library operation to its exact SQL inputs and actor."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion

# The order and types match each public SQL receiver's jsonb_build_array.
_CALLS = {
    "transfer_create": ("transfer.create", ("uuid", "uuid", "jsonb")),
    "transfer_cancel": ("transfer.cancel", ("uuid", "uuid")),
    "transfer_dispatch_failed": ("transfer.dispatch_failed", ("uuid", "uuid")),
    "transfer_record": ("transfer.record", ("uuid", "uuid", "uuid", "jsonb", "jsonb")),
    "transfer_dependency": (
        "transfer.dependency",
        ("uuid", "uuid", "uuid", "jsonb", "jsonb", "jsonb"),
    ),
    "transfer_entries": ("transfer.read", ("uuid", "uuid", "text", "bigint", "integer")),
    "root": ("root", ("uuid",)),
    "personal_folder": ("personal", ("uuid",)),
    "create_folder": ("folder.create", ("uuid", "uuid", "text")),
    "rename_folder": ("folder.rename", ("uuid", "uuid", "text")),
    "ensure_paths": ("paths.create", ("uuid", "uuid", "text[]")),
    "create_shortcut": ("shortcut.create", ("uuid", "uuid", "text", "uuid", "text")),
    "rename_shortcut": ("shortcut.rename", ("uuid", "uuid", "text")),
    "move": ("move", ("uuid", "jsonb", "uuid", "boolean")),
    "set_folder_access": ("folder.access", ("uuid", "uuid", "jsonb", "uuid[]", "boolean")),
    "access_names": ("access.names", ("uuid", "uuid[]")),
    "access_vocabulary": ("access.vocabulary", ("uuid",)),
    "item_access": ("item.access", ("uuid", "text", "uuid", "text", "text")),
    "trash": ("trash", ("uuid", "jsonb", "boolean")),
    "restore": ("restore", ("uuid", "uuid[]")),
    "delete_forever": ("delete", ("uuid", "uuid[]")),
}


def authorize_call(
    session: Session,
    actor: AuthUser | None,
    function: str,
    parameters: dict[str, Any],
) -> None:
    """Call after visibility, capability and classification-authority checks.

    An absent actor mints no authorization: system-only maintenance can still
    use the schema-owner path, while runtime SQL remains refused by the receiver.
    """
    if actor is None:
        return
    suffix, types = _CALLS[function]
    if len(parameters) != len(types) or actor.principal_kind not in ("user", "service_account"):
        raise ValueError("Invalid Library authorization inputs")
    arguments = ", ".join(
        f"CAST(:{name} AS {kind})" for name, kind in zip(parameters, types, strict=True)
    )
    project_id = next(iter(parameters.values()))
    stamp = session.execute(
        text(
            "SELECT p.tenant_id, pg_current_xact_id()::text AS transaction, "
            "'args:' || encode(public.digest(convert_to(jsonb_build_array("
            + arguments
            + ")::text, 'UTF8'), 'sha256'), 'hex') AS target "
            "FROM projects p WHERE p.id=CAST(:project AS uuid)"
        ),
        {**parameters, "project": project_id},
    ).one_or_none()
    if stamp is None:
        raise ValueError("Project not found")
    payload, signature = sign_auth_assertion(
        "lodge-db:library-operation",
        {
            "project": str(project_id),
            "tenant": str(stamp.tenant_id) if stamp.tenant_id else None,
            "principal_kind": actor.principal_kind,
            "actor": actor.user_id,
            "transaction": stamp.transaction,
            "operation": "library." + suffix,
            "targets": [stamp.target],
        },
    )
    session.execute(
        text("SELECT lodge_authorize_library_call(:payload, :signature)"),
        {"payload": payload, "signature": signature},
    )
