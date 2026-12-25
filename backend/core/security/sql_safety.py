"""SQL identifier validation and quoting.

Postgres cannot bind identifiers (table names, column names, index names)
as query parameters — they must be interpolated into the SQL text. This
module is the single source of truth for the regex allowlists and quoting
helpers that make interpolation safe.

Every site in the codebase that builds DDL or references a dynamic table
name imports from here. Duplicating the regex in multiple modules led to
subtle drift (different length caps, different char classes). Keep it
here and here only.
"""

from __future__ import annotations

import re
import uuid

# Postgres identifier rule: start with a letter or underscore, then
# letters/digits/underscores. 63 bytes is NAMEDATALEN - 1, the hard limit.
PG_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

# Project-scoped data-table naming convention: `data_<8 hex chars>_<safe name>`.
# Used by `create_table_from_dataframe` and any call site that needs to
# validate a stored `pg_table_name` before reinterpolating it.
PG_DATA_TABLE_RE = re.compile(r"^data_[a-z0-9]{8}_[a-z0-9_]{1,40}$")


def suggest_identifier(value: str) -> str:
    """A name close to *value* that satisfies :data:`PG_IDENT_RE`.

    Deliberately mechanical rather than clever: lowercase, non-word runs to
    underscores, and a prefix when the name starts with a digit. The point is
    to hand back something that can be pasted, not to guess at intent.
    """
    slug = re.sub(r"[^a-z0-9_]+", "_", value.strip().lower()).strip("_")
    if not slug:
        return "column_1"
    if slug[0].isdigit():
        # Leading digits are the common case -- a column named for a calibre,
        # a year, a version. A prefix keeps the original reading intact.
        slug = f"col_{slug}"
    return slug[:63]


def identifier_rejection(value: str, *, kind: str = "column") -> str:
    """Explain which identifier rule *value* broke, and how to fix it.

    :data:`PG_IDENT_RE` folds four unrelated requirements into one pattern, so
    a single "unsafe name" message covered a genuine injection risk, a name
    that merely starts with a digit, and one that is merely capitalised.
    Reporting all three as "unsafe" sends the reader hunting for a security
    problem that is not there, and buries the one-character fix.
    """
    if not value:
        reason = f"a {kind} name cannot be empty"
    elif value[0].isdigit():
        reason = f"a {kind} name cannot start with a digit"
    elif not re.fullmatch(r"[A-Za-z0-9_]+", value):
        reason = f"a {kind} name may only contain letters, digits, and underscores"
    elif value != value.lower():
        reason = f"a {kind} name must be lowercase"
    elif len(value) > 63:
        reason = f"a {kind} name is limited to 63 characters, and this one is {len(value)}"
    else:  # pragma: no cover - the four clauses above are exhaustive today
        reason = f"a {kind} name must start with a letter or underscore"
    return f"Cannot use {value!r} as a {kind} name: {reason}. Try {suggest_identifier(value)!r}."


class InvalidIdentifierError(ValueError):
    """A caller-supplied name is not a safe SQL identifier.

    A ``ValueError`` subclass so existing ``except ValueError`` callers keep
    working. ``backend.main`` answers it with 422: identifiers reach this
    guard from request input (column names in mappings, filters, profiles),
    and a bare 500 hid the one-word fix from API and MCP callers.
    """


def validate_identifier(value: str, label: str = "identifier") -> str:
    """Raise ``InvalidIdentifierError`` if *value* is not a safe SQL identifier.

    Returns *value* unchanged on success for ergonomic inline use.
    """
    if not isinstance(value, str) or not PG_IDENT_RE.fullmatch(value):
        raise InvalidIdentifierError(
            f"Invalid {label}: {value!r}. Must match {PG_IDENT_RE.pattern}"
        )
    return value


def is_valid_data_table_name(name: str) -> bool:
    """Check that *name* matches the project-scoped data-table convention."""
    return isinstance(name, str) and bool(PG_DATA_TABLE_RE.fullmatch(name))


def quote_ident(identifier: str) -> str:
    """Wrap *identifier* in double quotes, escaping any embedded quotes.

    Provides defence-in-depth on top of :func:`validate_identifier`: even
    if the regex is bypassed or loosened in the future, the quoting
    prevents SQL injection through identifier names.
    """
    escaped = identifier.replace('"', '""')
    return f'"{escaped}"'


def escape_ilike(value: str) -> str:
    """Escape SQL LIKE wildcards for a bound ILIKE pattern."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_data_table_name(
    project_id: uuid.UUID, display_name: str, *, suffix: str | None = None
) -> str:
    """Build a project-scoped Postgres table name from a user display name.

    The output always matches :data:`PG_DATA_TABLE_RE`. Non-alphanumeric
    characters are stripped, the name is truncated to fit under Postgres'
    63-byte identifier limit, and the project id gives namespace isolation.
    ``suffix`` (lowercase alphanumerics) is kept intact after truncation;
    ``allocate_data_table_name`` uses it to separate names that collide.
    """
    short_id = str(project_id).replace("-", "")[:8]
    safe_name = re.sub(r"[^a-z0-9_]", "_", display_name.lower().strip())
    safe_name = re.sub(r"_+", "_", safe_name).strip("_")
    if not safe_name or safe_name[0].isdigit():
        safe_name = "col_" + safe_name
    if suffix is None:
        return f"data_{short_id}_{safe_name[:40]}"
    if not re.fullmatch(r"[a-z0-9]{1,16}", suffix):
        raise ValueError("physical table name suffix must be 1-16 lowercase alphanumerics")
    return f"data_{short_id}_{safe_name[: 39 - len(suffix)]}_{suffix}"
