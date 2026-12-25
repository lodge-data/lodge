from __future__ import annotations

import re


def strip_trailing_statement_semicolons(sql: str) -> str:
    """Remove harmless statement terminators before subquery wrapping.

    The SQL tools validate that callers submit a single SELECT statement,
    then wrap it as ``SELECT * FROM (<sql>) AS _q LIMIT ...``. DuckDB does
    not accept a semicolon inside that parenthesized subquery, while users
    and LLMs commonly include one at the end of ordinary SQL.
    """

    cleaned = sql.strip()
    while cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
    return cleaned


def _identifier_aliases(table: dict) -> set[str]:
    aliases: set[str] = set()
    # Catalog results expose both the durable DataTable UUID (``id``) and the
    # SQL relation name. Models occasionally copy the UUID into FROM after a
    # catalog call. It is safe to accept that alias because this map is built
    # from the current project's tables and validation still runs after the
    # rewrite.
    for key in ("id", "display_name", "pg_table_name", "source_filename"):
        raw = table.get(key)
        if isinstance(raw, str) and raw.strip():
            aliases.add(raw.strip())
    display_name = table.get("display_name")
    if isinstance(display_name, str) and display_name.strip():
        slug = re.sub(r"[^a-z0-9]+", "_", display_name.lower()).strip("_")
        if slug:
            aliases.add(slug)
    return aliases


def rewrite_project_table_aliases(sql: str, tables_meta: list[dict]) -> str:
    """Rewrite project table display aliases to physical pg_table_name values.

    The agent sees both the human table title and the physical table
    identifier. Users naturally mention titles, and models often write
    ``FROM "Contacts"`` or ``FROM contacts``. The DuckDB execution layer
    registers tables under pg_table_name, so this helper accepts safe project
    aliases and rewrites them before validation. It deliberately only rewrites
    exact whole identifiers that come from the current project catalog.
    """

    def replace_outside_single_quotes(text: str, pattern: str, replacement: str) -> str:
        parts = re.split(r"('(?:''|[^'])*')", text)
        for idx in range(0, len(parts), 2):
            parts[idx] = re.sub(pattern, replacement, parts[idx], flags=re.IGNORECASE)
        return "".join(parts)

    rewritten = sql
    replacements: list[tuple[str, str]] = []
    for table in tables_meta:
        pg_name = table.get("pg_table_name")
        if not isinstance(pg_name, str) or not pg_name:
            continue
        for alias in _identifier_aliases(table):
            if alias == pg_name:
                continue
            replacements.append((alias, pg_name))

    for alias, pg_name in sorted(replacements, key=lambda item: len(item[0]), reverse=True):
        quoted_alias = alias.replace('"', '""')
        rewritten = replace_outside_single_quotes(
            rewritten,
            rf'"{re.escape(quoted_alias)}"',
            f'"{pg_name}"',
        )
        # UUID-backed DataTable ids and source filenames may contain hyphens;
        # accept those exact aliases outside quotes as well. The replacement
        # is still bounded to a catalog value and runs before SQL validation.
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*|[0-9A-Fa-f-]{8,}", alias):
            rewritten = replace_outside_single_quotes(
                rewritten,
                rf"(?<![\w.]){re.escape(alias)}(?![\w.])",
                pg_name,
            )
    return rewritten
