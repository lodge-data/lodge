"""Parser-level validation helpers for sandboxed agent SQL."""

from __future__ import annotations

from typing import Any

from sqlparse.sql import Identifier, IdentifierList, Parenthesis, Statement, TokenList
from sqlparse.tokens import CTE, DML, Comment, Keyword, Literal, Name, Punctuation

from backend.core.transforms.sql import parse_limits

_DENIED_FUNCTIONS: frozenset[str] = frozenset(
    {
        # File / directory access
        "pg_read_file",
        "pg_read_binary_file",
        "pg_read_server_files",
        "pg_ls_dir",
        "pg_ls_logdir",
        "pg_ls_waldir",
        "pg_ls_tmpdir",
        "pg_ls_archive_statusdir",
        "pg_stat_file",
        # Large-object raw IO
        "lo_import",
        "lo_export",
        "lo_get",
        "lo_put",
        "lo_from_bytea",
        # Foreign-server dispatch
        "dblink",
        "dblink_exec",
        "dblink_send_query",
        "dblink_fetch",
        # Process / session control
        "pg_terminate_backend",
        "pg_cancel_backend",
        "pg_reload_conf",
        "pg_rotate_logfile",
        # SQL-level COPY shortcuts exposed as functions
        "pg_copy_from",
        # Functions that execute a query string or dump a named relation. The
        # string argument is never parsed as a table reference, so these read
        # any table in the database past the FROM/JOIN allowlist.
        "query_to_xml",
        "query_to_xmlschema",
        "query_to_xml_and_xmlschema",
        "cursor_to_xml",
        "cursor_to_xmlschema",
        "table_to_xml",
        "table_to_xmlschema",
        "table_to_xml_and_xmlschema",
        "schema_to_xml",
        "schema_to_xmlschema",
        "schema_to_xml_and_xmlschema",
        "database_to_xml",
        "database_to_xmlschema",
        "database_to_xml_and_xmlschema",
        "ts_stat",
        "ts_rewrite",
        # Session settings: set_config can rewrite search_path and so what an
        # unqualified allowlisted name resolves to.
        "set_config",
        "current_setting",
    }
)


def _split_statements(sql: str) -> list[Statement]:
    """Parse *sql* and return only non-empty top-level statements."""
    return [stmt for stmt in parse_limits.parse(sql) if str(stmt).strip()]


def _statement_type(stmt: Statement) -> str:
    """Return the DML/DDL type of the top-level statement."""
    kind = stmt.get_type()
    if kind != "UNKNOWN":
        return kind
    for tok in stmt.flatten():
        if tok.ttype is DML:
            return tok.normalized.upper()
    return "UNKNOWN"


def _extract_cte_names(stmt: Statement) -> set[str]:
    """Collect the local names introduced by a leading WITH clause."""
    names: set[str] = set()
    tokens = list(stmt.tokens)
    for i, tok in enumerate(tokens):
        if tok.ttype is CTE:
            for nxt in tokens[i + 1 :]:
                if nxt.is_whitespace:
                    continue
                if isinstance(nxt, IdentifierList):
                    for ident in nxt.get_identifiers():
                        name = ident.get_real_name()
                        if name:
                            names.add(name.lower())
                elif isinstance(nxt, Identifier):
                    name = nxt.get_real_name()
                    if name:
                        names.add(name.lower())
                break
    return names


def _is_from_or_join(tok: Any) -> bool:
    if tok.ttype is Keyword:
        value = tok.normalized.upper()
        return value == "FROM" or value.endswith("JOIN")
    return False


def _collect_ident(ident: Identifier, tables: set[str]) -> None:
    """Record a table reference, keeping any schema qualifier."""
    name = ident.get_real_name()
    parent = ident.get_parent_name()
    if not name:
        return
    if parent:
        tables.add(f"{parent}.{name}".lower())
    else:
        tables.add(name.lower())


def _walk_for_tables(token_list: TokenList, tables: set[str]) -> None:
    """Populate *tables* with every identifier that appears in FROM/JOIN."""
    from_seen = False
    for tok in token_list.tokens:
        if from_seen and not tok.is_whitespace:
            if tok.ttype is Keyword:
                value = tok.normalized.upper()
                if value.endswith("JOIN"):
                    continue
                if value in ("ON", "AS", "ONLY", "USING"):
                    continue
                from_seen = False
            elif isinstance(tok, IdentifierList):
                for ident in tok.get_identifiers():
                    first_real = next((s for s in ident.tokens if not s.is_whitespace), None)
                    if isinstance(first_real, Parenthesis):
                        _walk_for_tables(first_real, tables)
                    else:
                        _collect_ident(ident, tables)
                from_seen = False
            elif isinstance(tok, Identifier):
                first_real = next((s for s in tok.tokens if not s.is_whitespace), None)
                if isinstance(first_real, Parenthesis):
                    _walk_for_tables(first_real, tables)
                else:
                    _collect_ident(tok, tables)
                from_seen = False
            elif isinstance(tok, Parenthesis):
                _walk_for_tables(tok, tables)
                from_seen = False
        if _is_from_or_join(tok):
            from_seen = True
        if tok.is_group:
            _walk_for_tables(tok, tables)


def _extract_table_refs(stmt: Statement) -> set[str]:
    refs: set[str] = set()
    _walk_for_tables(stmt, refs)
    return refs


def _find_denied_function(stmt: Statement) -> str | None:
    """Return the first denied function name appearing in *stmt*, or None."""
    flat = list(stmt.flatten())
    for index, token in enumerate(flat[:-2]):
        if (
            token.ttype is Name
            and str(token).lower() == "u"
            and str(flat[index + 1]) == "&"
            and flat[index + 2].ttype is Literal.String.Symbol
        ):
            return "Unicode-escaped identifiers"
    flat = [token for token in flat if not token.is_whitespace and token.ttype not in Comment]
    for i, tok in enumerate(flat):
        raw = str(tok)
        if tok.ttype is Name:
            candidate = raw.lower()
        elif str(tok.ttype) == "Token.Literal.String.Symbol" and raw.startswith('"'):
            candidate = raw.strip('"').replace('""', '"').lower()
        else:
            continue
        if candidate not in _DENIED_FUNCTIONS and not candidate.startswith("lodge_"):
            continue
        for nxt in flat[i + 1 :]:
            if nxt.is_whitespace:
                continue
            if nxt.ttype is Punctuation and str(nxt) == "(":
                return candidate
            break
    return None


def _has_select_into(stmt: Statement) -> bool:
    """Detect the Postgres ``SELECT ... INTO newtable`` form."""
    for tok in stmt.flatten():
        if tok.ttype is Keyword and tok.normalized.upper() == "INTO":
            return True
    return False


class SqlExecValidationMixin:
    _READ_TYPES: frozenset[str]
    _tables_meta: list[dict[str, Any]]

    @property
    def _allowed_relation_names(self) -> set[str]:
        return {table["pg_table_name"] for table in self._tables_meta}

    def _validate(self, sql: str) -> tuple[Statement, set[str]] | dict[str, str]:
        """Parse + validate *sql*."""
        if not sql.strip():
            return {"error": "No SQL query provided"}

        try:
            statements = _split_statements(sql)
        except parse_limits.SqlTooComplexError as exc:
            return {"error": str(exc)}
        if len(statements) == 0:
            return {"error": "No SQL query provided"}
        if len(statements) > 1:
            return {"error": "Only a single SQL statement is allowed"}

        stmt = statements[0]
        stmt_type = _statement_type(stmt)
        if stmt_type not in self._READ_TYPES:
            return {
                "error": (f"Only SELECT (or WITH...SELECT) is allowed; got {stmt_type}."),
            }

        if _has_select_into(stmt):
            return {
                "error": (
                    "SELECT ... INTO is not allowed. Use save_as to "
                    "materialize results into a new DataTable."
                ),
            }

        denied = _find_denied_function(stmt)
        if denied is not None:
            return {
                "error": (
                    f"Function {denied!r} is not allowed. This tool runs "
                    "SQL against project data tables only; functions "
                    "that read server state or reach outside the "
                    "database are blocked."
                ),
            }

        cte_names = _extract_cte_names(stmt)
        refs = _extract_table_refs(stmt)
        allowed = self._allowed_relation_names
        available = ", ".join(sorted(allowed)) or "(none)"
        qualified = {ref for ref in refs if "." in ref}
        if qualified:
            # A schema-qualified ref is almost always a reach for a system
            # catalog (pg_catalog.pg_tables) to discover what exists, so name
            # what exists here too. Without it this branch alone sent the caller
            # away with no way to find the relation it was looking for.
            return {
                "error": (
                    "Schema-qualified table references are not allowed: "
                    f"{', '.join(sorted(qualified))}. Reference project "
                    f"tables by their pg_table_name only. Available: {available}"
                ),
            }

        unauthorized = refs - allowed - cte_names
        if unauthorized:
            return {
                "error": (
                    f"Table(s) not accessible in this project: "
                    f"{', '.join(sorted(unauthorized))}. Available: {available}"
                ),
            }

        if not (refs & allowed):
            return {
                "error": (
                    f"Query must reference at least one project data table. Available: {available}"
                ),
            }

        return stmt, cte_names
