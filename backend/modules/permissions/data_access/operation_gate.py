"""Batched non-read operation gates for governed ontology reads and writes.

Row-level security already decides which records and protected values a caller
can read. Writes, exports, embeds, agent contexts and aggregates can carry
additional operation-only requirements (``operation_rule_contributions``). This
module states those gates in the two forms readers need:

* :func:`operation_admitted_sql` is a SQL predicate for enumerations that must
  exclude denied targets before pagination, counts and ordering. It evaluates
  the denial set once per statement (an InitPlan), never once per row.
* :func:`require_operation` decides for a single target after its governed
  read. Batches use :mod:`~backend.modules.permissions.data_access.record_admission`.

A public read (``public_disclosure()``) is also a release to the public, so it
additionally requires ``embed`` for every target, whatever operation it asks.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Collection

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_requirements import (
    admitted_tuple_evidence,
)
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    required_operations,
)
from backend.modules.permissions.data_access.rules import AccessOperation
from backend.modules.permissions.disclosure import is_public_disclosure

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_COLUMN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?")
_INSUFFICIENT_PRIVILEGE = "42501"


class OperationRefused(PermissionError):
    """The target is unreadable or the operation is denied for it.

    Callers answer with the same response as a missing target. The message never
    names the target, the requirement or any value.
    """


class FieldWriteRefused(OperationRefused):
    """The record may be written, but not one or more of the named fields.

    Raised only after the whole record was admitted, so saying so discloses
    nothing the caller cannot already read: the record, and the names they sent.
    """

    code = "field_not_editable"

    def __init__(self, properties: Collection[str]) -> None:
        self.properties = tuple(sorted(properties))
        super().__init__("You cannot edit these fields: " + ", ".join(self.properties))

    def as_detail(self) -> dict[str, object]:
        return {"code": self.code, "message": str(self), "properties": list(self.properties)}


def operation_admitted_sql(
    *,
    kind: AssetKind,
    id_sql: str,
    candidate_ids_sql: str,
    operation: AccessOperation,
    prefix: str,
    project_param: str = "project_id",
    property_param: str | None = None,
) -> tuple[str, dict[str, object]]:
    """A predicate true when ``id_sql`` is admitted for ``operation``.

    ``candidate_ids_sql`` is a builder-owned ``SELECT`` of the ids the denial
    probe considers; it must cover every value ``id_sql`` can take and must not
    reference the enclosing row, so PostgreSQL evaluates the probe once per
    statement. ``property_param`` names a bind holding one property name: a
    target whose requirement for that property is not met is then excluded too.
    The enclosing statement binds ``:{project_param}``. Returns ``("TRUE", {})``
    when nothing beyond row-level security applies.
    """

    if not _COLUMN.fullmatch(id_sql):
        raise ValueError(f"invalid id column: {id_sql!r}")
    for name in (prefix, project_param, *([property_param] if property_param else [])):
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"invalid SQL identifier: {name!r}")
    operations = required_operations(operation)
    if not operations:
        return "TRUE", {}
    denied_field = (
        f"denied.property_name IN ('', :{property_param})"
        if property_param is not None
        else "denied.property_name = ''"
    )
    # The first arm is an InitPlan asking whether anything of this kind can be
    # denied at all. When it cannot, OR never evaluates the second arm, so the
    # candidate list (every such record of the project, read through row
    # security) is not built.
    predicate = (
        f"((SELECT NOT lodge_access_operations_may_deny(:{project_param}, :{prefix}_kind, "
        f"CAST(:{prefix}_operations AS text[]))) "
        f"OR {id_sql} <> ALL(ARRAY("
        f"SELECT denied.target_id "
        f"FROM unnest(CAST(:{prefix}_operations AS text[])) AS {prefix}_operation, "
        f"LATERAL lodge_denied_access_operations(:{project_param}, :{prefix}_kind, "
        f"ARRAY({candidate_ids_sql}), {prefix}_operation) AS denied "
        f"WHERE {denied_field})))"
    )
    return predicate, {f"{prefix}_operations": list(operations), f"{prefix}_kind": kind.value}


def require_operation(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    target_id: uuid.UUID,
    operation: AccessOperation,
    *,
    properties: Collection[str] | None = (),
) -> None:
    """Refuse ``operation`` on one already-read target, optionally on selected fields.

    ``properties`` selects the fields the operation discloses or changes: ``()``
    checks only the whole target, ``None`` every field. A write is admitted
    through :func:`admitted_tuple_evidence`, which also refuses a target whose
    read requirements are unmet or still applying.

    A write refused for named fields of a target the caller may write raises
    :class:`FieldWriteRefused`; every other refusal is the uniform
    :class:`OperationRefused`, which says nothing about the target.
    """

    writing = operation == "write"
    if writing:
        try:
            _admit_write(session, project_id, kind, target_id, properties)
        except OperationRefused as refused:
            if not properties:
                raise
            _admit_write(session, project_id, kind, target_id, ())
            if len(properties) > 1 and kind in (AssetKind.ENTITY, AssetKind.RELATIONSHIP):
                # Admission already refused the entire edit. Report only submitted
                # names denied by protected reads or write requirements.
                hidden = session.scalars(
                    text("SELECT property_name FROM lodge_hidden_properties(:kind, ARRAY[:id])"),
                    {"kind": kind.value, "id": target_id},
                )
                blocked = set(hidden).union(
                    operation_denials(session, project_id, kind, [target_id], "write").get(
                        target_id, ()
                    )
                )
                if not (properties := blocked.intersection(properties)):
                    raise
            raise FieldWriteRefused(properties) from refused
        if not is_public_disclosure():
            return
        operation = "read"
    denied = operation_denials(session, project_id, kind, [target_id], operation).get(
        target_id, frozenset()
    )
    if "" in denied or (denied and properties is None):
        raise OperationRefused("The selected content is not available")
    if refused_fields := denied.intersection(properties or ()):
        if writing:
            raise FieldWriteRefused(refused_fields)
        raise OperationRefused("The selected content is not available")


def _admit_write(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    target_id: uuid.UUID,
    properties: Collection[str] | None,
) -> None:
    try:
        with session.begin_nested():
            admitted_tuple_evidence(
                session, project_id, kind, target_id, "write", properties=properties
            )
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) != _INSUFFICIENT_PRIVILEGE:
            raise
        raise OperationRefused("The selected content is not available") from exc


__all__ = [
    "FieldWriteRefused",
    "OperationRefused",
    "operation_admitted_sql",
    "require_operation",
]
