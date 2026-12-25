"""Lossless relationship identity conversion to the target table's declared types.

Entity identity hashes retain their persisted representation. Only a requested
foreign identity is converted, before looking up that existing hash.
"""

from __future__ import annotations

import math
import re
import struct
import uuid
from collections.abc import Callable
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

from sqlmodel import Session

from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import _json_safe_scalar

_INTEGER_BITS = {
    "TINYINT": 8,
    "SMALLINT": 16,
    "INT2": 16,
    "INTEGER": 32,
    "INT": 32,
    "INT4": 32,
    "BIGINT": 64,
    "INT8": 64,
    "HUGEINT": 128,
}
_FLOATS = {"FLOAT", "DOUBLE", "DOUBLE PRECISION", "REAL", "FLOAT4", "FLOAT8"}


def target_column_types(
    session: Session,
    mapping: TabularOntologyMapping,
    *,
    datatable_id: uuid.UUID | None = None,
    check: Callable[[], None] | None = None,
    current_source: bool = False,
    source_transaction_id: uuid.UUID | None = None,
) -> dict[str, str]:
    """The identity column types of the mapping's table, read on the mapping project's Main.

    The table may belong to another project; for the selected branch's own
    project the scope changes nothing.
    """

    from backend.modules.ontology.tabular_mapping.materialization.target_schema import (
        arrow_identity_types,
        target_snapshot_schema,
    )

    with owner_main_scope(mapping.project_id, session):
        table = session.get(DataTable, datatable_id or mapping.datatable_id)
        if table is None or (table.tenant_id, table.project_id) != (
            mapping.tenant_id,
            mapping.project_id,
        ):
            raise ValueError("relationship target table is missing or outside mapping scope")
        schema = target_snapshot_schema(
            session,
            table,
            mapping,
            check=check or (lambda: None),
            current_source=current_source or datatable_id is not None,
            source_transaction_id=source_transaction_id,
        )
        if schema is not None:
            return arrow_identity_types(schema)
        return {str(column["name"]): str(column.get("type", "")) for column in table.columns}


def coerce_target_identity(
    identity: dict[str, Any],
    column_types: dict[str, str],
    serialized_source_types: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Return the target representation, or no match for a lossy conversion.

    Text targets and leading-zero strings remain distinct. Decimal targets
    retain their declared scale, including JSON-safe decimal strings. Missing
    values retain the caller's existing null/blank policy.
    """
    result = {}
    try:
        for name, value in identity.items():
            kind = column_types.get(name, "").strip().upper()
            source_kind = (serialized_source_types or {}).get(name, "").strip().upper()
            if isinstance(value, str) and source_kind.startswith(("DECIMAL", "NUMERIC")):
                # Restore a declared decimal serialized by the join ledger.
                # A text source never enters this path; leading zeros stay text.
                if kind in _INTEGER_BITS or kind in _FLOATS:
                    value = Decimal(_coerce(value, source_kind))
            result[name] = _coerce(value, kind)
    except (TypeError, ValueError, OverflowError, InvalidOperation):
        return None
    return result


def _coerce(value: Any, kind: str) -> Any:
    if value is None or value == "":
        return value
    if kind in _INTEGER_BITS:
        if type(value) is bool or not isinstance(value, (int, float, Decimal)):
            raise ValueError("non-numeric integer identity")
        if isinstance(value, float) and (
            not math.isfinite(value) or not value.is_integer() or abs(value) > 2**53
        ):
            raise ValueError("inexact integer identity")
        integer = int(value)
        if integer != value:
            raise ValueError("fractional integer identity")
        bits = _INTEGER_BITS[kind]
        if not -(2 ** (bits - 1)) <= integer < 2 ** (bits - 1):
            raise ValueError("integer identity exceeds target range")
        return integer
    if kind in _FLOATS:
        if type(value) is bool or not isinstance(value, (int, float, Decimal)):
            raise ValueError("non-numeric floating identity")
        floating = float(value)
        if kind in {"FLOAT", "REAL", "FLOAT4"}:
            floating = struct.unpack("f", struct.pack("f", floating))[0]
        if not math.isfinite(floating) or floating != value:
            raise ValueError("inexact floating identity")
        return floating
    decimal_type = re.fullmatch(r"(?:DECIMAL|NUMERIC)\((\d+),\s*(\d+)\)", kind)
    if decimal_type:
        precision, scale = map(int, decimal_type.groups())
        if not 1 <= precision <= 76 or not 0 <= scale <= precision:
            raise ValueError("unsupported decimal identity precision")
        if type(value) is bool:
            raise ValueError("boolean decimal identity")
        # JSON-safe decimal source values are already strings. Accept only their
        # canonical decimal spelling, preserving leading-zero text identities.
        decimal = Decimal(value)
        if isinstance(value, str) and str(decimal) != value:
            raise ValueError("noncanonical decimal text identity")
        with localcontext() as context:
            context.prec = max(precision, len(decimal.as_tuple().digits)) + scale + 2
            quantized = decimal.quantize(Decimal(1).scaleb(-scale))
        if (
            not decimal.is_finite()
            or quantized != decimal
            or abs(quantized) >= Decimal(10) ** (precision - scale)
        ):
            raise ValueError("inexact decimal identity")
        return str(quantized)
    if kind in {"BOOLEAN", "BOOL"} and type(value) is not bool:
        raise ValueError("non-boolean identity")
    if (
        kind in {"TEXT", "STRING", "VARCHAR", "CHAR"} or kind.startswith(("VARCHAR(", "CHAR("))
    ) and not isinstance(value, str):
        raise ValueError("non-text identity")
    return _json_safe_scalar(value)


__all__ = ["coerce_target_identity", "target_column_types"]
