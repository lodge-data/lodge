"""SQL transform validation and caller-facing error helpers."""

from __future__ import annotations

import re
import uuid

import sqlparse
from sqlparse.tokens import CTE, DDL, DML, Keyword, Name, Punctuation

from backend.core.transforms.errors import TransformExecutionError
from backend.core.transforms.sql import parse_limits

# Caller-facing messages. Generic — the runtime exception text
# from psycopg2 (which can include schema names, server names,
# DB names) goes into ``logger.exception`` only.
_MSG_NOT_SQL = "transform.kind must be 'sql' for this executor"
_MSG_EMPTY = "source_code is empty; nothing to execute"
_MSG_MULTI_STMT = "source_code must contain exactly one statement"
_MSG_NOT_SELECT = "source_code must be a SELECT statement"
_MSG_DDL_REJECTED = (
    "source_code contains a DDL keyword (CREATE / DROP / ALTER / TRUNCATE) and was rejected"
)
_MSG_DML_REJECTED = (
    "source_code contains a non-SELECT DML keyword (INSERT / UPDATE "
    "/ DELETE / MERGE) and was rejected"
)
_MSG_DANGEROUS_KEYWORD = "source_code contains a dangerous keyword and was rejected"
_MSG_SESSION_SETTING = "source_code may not change session settings (set_config) and was rejected"
_MSG_BAD_OUTPUT_NAME = (
    "transform display_name produced an unsafe output table name; rename and retry"
)
_MSG_EXEC_FAILED = "transform execution failed; see server logs"


# DuckDB exception classes whose message text comes directly from
# the user's SQL plus the data they're querying — safe to surface
# to the caller. Anything outside this set may leak internal blob
# paths or subsystem state, so we keep the generic message for
# those. The match is by ``type(exc).__name__`` to avoid importing
# duckdb at module load — the library is a hard dependency of the
# query path, not the executor module.
_USER_ATTRIBUTABLE_DUCKDB_CLASSES = frozenset(
    {
        # User wrote invalid SQL syntax.
        "ParserException",
        # User referenced a column / alias / function that doesn't
        # resolve against the registered tables.
        "BinderException",
        # User referenced a schema / catalog object that doesn't
        # exist.
        "CatalogException",
        # User tried a type cast / arithmetic that's not allowed
        # for the operand types.
        "ConversionException",
        # User passed an invalid argument to a function (e.g.
        # negative limit, non-integer to date_trunc).
        "InvalidInputException",
        # Aggregate / window function used incorrectly.
        "InvalidTypeException",
        # User-friendly variants of the above raised by newer
        # duckdb releases. Names match what duckdb-python exports
        # on the ``duckdb`` module so a misspelling stays in the
        # generic bucket rather than silently leaking.
        "NotImplementedException",
        "OutOfRangeException",
    }
)


def _user_attributable_sql_message(prefix: str, exc: BaseException) -> str:
    """Build a caller-facing SQL error message that surfaces the
    user-attributable portion of a DuckDB failure.

    ``prefix`` is the static description (e.g. "SQL execution
    failed"). If ``exc.__cause__`` is a DuckDB exception in the
    user-attributable allowlist, the cause's class name + message
    are appended so callers see "SQL execution failed: BinderError:
    column 'foo' not found". Otherwise the prefix is returned with
    a "see server logs" tail so internal subsystem messages stay
    out of the response.
    """
    cause = getattr(exc, "__cause__", None)
    if cause is None:
        return f"{prefix}; see server logs"
    cause_class = type(cause).__name__
    if cause_class not in _USER_ATTRIBUTABLE_DUCKDB_CLASSES:
        return f"{prefix}; see server logs"
    # DuckDB exceptions stringify into the user-facing text. Cap
    # the surfaced length so a pathological multi-line error
    # doesn't blow up the HTTP response budget.
    msg = str(cause).strip()
    if len(msg) > 1024:
        msg = msg[:1024] + "..."
    if not msg:
        return f"{prefix}: {cause_class}"
    return f"{prefix}: {cause_class}: {msg}"


# SQLSTATEs Postgres raises while it reads the statement, before it touches a
# row: the message repeats the author's own SQL and never contains data.
_USER_ATTRIBUTABLE_SQLSTATES = frozenset(
    {
        "42601",  # syntax error
        "42P01",  # undefined table
        "42703",  # undefined column
        "42702",  # ambiguous column
        "42803",  # grouping error
        "42804",  # datatype mismatch
        "42883",  # undefined function
    }
)


def _postgres_failure_message(exc: BaseException) -> str:
    """``_MSG_EXEC_FAILED``, or Postgres's reason when the SQL itself is wrong."""
    original = getattr(exc, "orig", None)
    if getattr(original, "pgcode", None) not in _USER_ATTRIBUTABLE_SQLSTATES:
        return _MSG_EXEC_FAILED
    reason = getattr(getattr(original, "diag", None), "message_primary", None)
    return f"transform execution failed: {reason[:1024]}" if reason else _MSG_EXEC_FAILED


# Postgres keywords that can write or escape the read-only
# intent regardless of the surrounding statement type. Caught
# as a substring-style deny because some of these (COPY, DO)
# don't appear in sqlparse's DDL/DML token classes but can
# absolutely cause damage. ``EXECUTE`` is intentionally NOT
# in this set: sqlparse classifies it as DML, so the non-
# SELECT DML branch catches it earlier with a clearer message.
# Adding it here would fire the wrong branch.
_DANGEROUS_KEYWORDS = frozenset(
    {
        "COPY",  # COPY TO/FROM file — server-side filesystem IO
        "DO",  # DO $$ ... $$ anonymous code blocks
        "GRANT",
        "REVOKE",
        "LISTEN",
        "NOTIFY",
        "VACUUM",
        "REINDEX",
        "CLUSTER",
        "LOCK",
    }
)


# Functions that change session settings. Transform SQL runs in the caller's
# transaction, where ``lodge.tenant_id`` and the principal settings identify
# the request for row-level security; set_config would let the SQL rewrite
# them (and search_path) for every statement after it.
_SESSION_SETTING_FUNCTIONS = frozenset({"set_config"})


def _calls_session_setting_function(tokens: list[sqlparse.sql.Token]) -> bool:
    for index, token in enumerate(tokens):
        if token.ttype is Name:
            name = str(token).lower()
        elif str(token.ttype) == "Token.Literal.String.Symbol" and str(token).startswith('"'):
            name = str(token).strip('"').replace('""', '"').lower()
        else:
            continue
        if name not in _SESSION_SETTING_FUNCTIONS:
            continue
        following = next((t for t in tokens[index + 1 :] if not t.is_whitespace), None)
        if following is not None and following.ttype is Punctuation and str(following) == "(":
            return True
    return False


# ---------------------------------------------------------------------
# Cross-project read enforcement
# ---------------------------------------------------------------------
#
# A transform's ``source_code`` runs as the API DB user (single shared
# Postgres role). Without enforcement, a user with project-A access
# could write ``SELECT * FROM data_<projB_prefix>_sensitive_rows`` and
# exfiltrate Project B's PHI into Project A's workspace. The Pydantic
# ``inputs`` field on the Transform model is documentation-only.
#
# The right long-term defense is per-project Postgres roles, but that
# is infrastructure scope. The application-layer defense here closes
# the highest-value hole: every table reference in the source must
# either match the project's data_<this-project>_ prefix OR be a CTE
# alias declared in the same statement. References to system tables
# (users, projects, audit_log, api_keys, …) and to other projects'
# data_* tables are rejected.
#
# Set-returning functions in FROM position (generate_series,
# unnest, jsonb_array_elements) are rejected by this regex too.
# That's intentional for the v1 executor — they can be allowlisted
# explicitly later if real workflows need them.

# CTE alias declarations:
#   WITH name AS (...)
#   WITH RECURSIVE name AS (...)
#   , name AS (...)        -- subsequent CTEs in same WITH
#   WITH name (col, ...) AS (...)
_CTE_DECL_RE = re.compile(
    r"(?:\bWITH\s+(?:RECURSIVE\s+)?|,\s*)"
    r'(?:"([^"]+)"|([a-z_][a-z0-9_]*))'
    r"(?:\s*\([^)]*\))?"  # optional column list
    r"\s+AS\s*\(",
    re.IGNORECASE | re.DOTALL,
)


def _extract_table_refs_and_ctes(cleaned: str) -> tuple[set[str], set[str]]:
    """Return ``(table_refs, cte_aliases)`` — both lowercase.

    A single regex pass per category. Schema-qualified
    references (``schema.table``) report only the table; the
    schema is fixed to ``public`` for transform output (see
    _read_columns) so qualifier mismatches are caught
    incidentally — but the primary defense is the prefix
    check on the table name itself.
    """
    # Find every FROM/JOIN target. The regex always matches the
    # leading identifier; if a dot is present, the post-dot
    # capture wins (the actual table name).
    refs: set[str] = set()
    # Walk the regex twice: once to capture the leading identifier,
    # once to capture the post-dot identifier. This is simpler than
    # juggling optional groups in a single pattern.
    leading_re = re.compile(
        r'\b(?:FROM|JOIN)\s+(?:"([^"]+)"|([a-z_][a-z0-9_]*))',
        re.IGNORECASE,
    )
    for m in leading_re.finditer(cleaned):
        leading = (m.group(1) or m.group(2) or "").lower()
        # Look ahead for ".<ident>" — if present, the leading
        # was the schema, the post-dot is the table.
        tail = cleaned[m.end() :]
        dot_match = re.match(r'\s*\.\s*(?:"([^"]+)"|([a-z_][a-z0-9_]*))', tail)
        if dot_match:
            refs.add((dot_match.group(1) or dot_match.group(2)).lower())
        else:
            refs.add(leading)

    ctes: set[str] = set()
    for m in _CTE_DECL_RE.finditer(cleaned):
        ctes.add((m.group(1) or m.group(2)).lower())

    return refs, ctes


def _extract_schema_qualified_refs(cleaned: str) -> set[str]:
    """Return unqualified table names referenced as ``schema.table``."""
    out: set[str] = set()
    schema_re = re.compile(
        r'\b(?:FROM|JOIN)\s+(?:"[^"]+"|[a-z_][a-z0-9_]*)'
        r'\s*\.\s*(?:"([^"]+)"|([a-z_][a-z0-9_]*))',
        re.IGNORECASE,
    )
    for match in schema_re.finditer(cleaned):
        out.add((match.group(1) or match.group(2)).lower())
    return out


def _validate_project_scoped(
    cleaned: str,
    project_id: uuid.UUID,
    *,
    allowed_refs: set[str] | None = None,
) -> None:
    """Reject if any table reference falls outside the project's
    ``data_<short_id>_`` namespace (and isn't a CTE alias)."""
    project_short = str(project_id).replace("-", "")[:8]
    allowed_prefix = f"data_{project_short}_"
    allowed_refs = {ref.lower() for ref in (allowed_refs or set())}

    refs, ctes = _extract_table_refs_and_ctes(cleaned)
    schema_qualified_refs = _extract_schema_qualified_refs(cleaned)

    for ref in sorted(refs):  # sorted = deterministic error message
        if ref in ctes:
            continue
        if ref in allowed_refs:
            if ref in schema_qualified_refs:
                raise TransformExecutionError(
                    f"source_code references input alias {ref!r} with a schema qualifier. "
                    "Transform input aliases must be referenced without a schema."
                )
            continue
        if not ref.startswith(allowed_prefix):
            raise TransformExecutionError(
                f"source_code references {ref!r}, which is outside this "
                f"project's data namespace. Transforms can only read tables "
                f"matching {allowed_prefix}<name>; cross-project reads and "
                "system-table reads are rejected. A file uploaded as orders.csv "
                f"is {allowed_prefix}orders_csv."
            )


def _statement_type(stmt: sqlparse.sql.Statement) -> str:
    """Return the statement's top-level DML/DDL type, upper-cased.

    ``Statement.get_type()`` returns UNKNOWN for ``WITH raw AS (...) SELECT``
    because sqlparse lexes a CTE name that is also a SQL keyword (raw, data,
    source, ...) as a plain keyword instead of an Identifier. For WITH
    statements fall back to the first DML/DDL keyword outside every
    parenthesis, which is the main statement that follows the CTE list. A
    CTE body is always parenthesised, so nested DML cannot be mistaken for
    the main statement here (it is rejected by the flatten walk anyway).
    """
    kind = stmt.get_type()
    if kind != "UNKNOWN":
        return kind
    first = stmt.token_first(skip_cm=True)
    if first is None or first.ttype is not CTE:
        return kind
    depth = 0
    for token in stmt.flatten():
        if token.ttype is Punctuation and str(token) == "(":
            depth += 1
        elif token.ttype is Punctuation and str(token) == ")":
            depth -= 1
        elif depth == 0 and token.ttype in (DML, DDL):
            return str(token).upper().strip()
    return kind


def _validate_select_only(source_code: str) -> str:
    """Return cleaned source ready for ``CREATE TABLE AS`` after
    confirming it is a single, pure SELECT. Raises
    :class:`TransformExecutionError` on any rejection branch."""
    try:
        cleaned = parse_limits.strip_comments(source_code).strip()
    except parse_limits.SqlTooComplexError as exc:
        raise TransformExecutionError(f"Transform {exc}") from exc
    if not cleaned:
        raise TransformExecutionError(_MSG_EMPTY)
    # Drop trailing semicolon — ``CREATE TABLE x AS (<select>;)``
    # is a syntax error; user-supplied source often has one.
    cleaned = cleaned.rstrip(";").strip()
    if not cleaned:
        raise TransformExecutionError(_MSG_EMPTY)

    try:
        parsed = parse_limits.parse(cleaned)
    except parse_limits.SqlTooComplexError as exc:
        raise TransformExecutionError(f"Transform {exc}") from exc
    if len(parsed) != 1:
        raise TransformExecutionError(_MSG_MULTI_STMT)
    stmt = parsed[0]
    if _statement_type(stmt) != "SELECT":
        raise TransformExecutionError(_MSG_NOT_SELECT)

    # Walk flattened tokens — sqlparse's ``flatten()`` recurses
    # through CTE bodies and subqueries. A ``WITH foo AS (DELETE
    # FROM y RETURNING *) SELECT ...`` reports its top-level
    # type as SELECT but the nested DELETE token surfaces here.
    for token in stmt.flatten():
        ttype = token.ttype
        if ttype is None:
            continue
        value_upper = str(token).upper().strip()
        if ttype in DDL:
            raise TransformExecutionError(_MSG_DDL_REJECTED)
        if ttype in DML and value_upper != "SELECT":
            raise TransformExecutionError(_MSG_DML_REJECTED)
        # ``ttype in Keyword`` covers Keyword, Keyword.CTE,
        # Keyword.DML, etc. Use the parent class check.
        if ttype in Keyword and value_upper in _DANGEROUS_KEYWORDS:
            raise TransformExecutionError(_MSG_DANGEROUS_KEYWORD)
    if _calls_session_setting_function(list(stmt.flatten())):
        raise TransformExecutionError(_MSG_SESSION_SETTING)

    return cleaned


__all__ = [
    "_MSG_BAD_OUTPUT_NAME",
    "_MSG_EXEC_FAILED",
    "_MSG_NOT_SQL",
    "_extract_schema_qualified_refs",
    "_extract_table_refs_and_ctes",
    "_postgres_failure_message",
    "_user_attributable_sql_message",
    "_validate_project_scoped",
    "_validate_select_only",
]
