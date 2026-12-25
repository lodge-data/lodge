"""Bind translation helpers for DuckDB SQL execution."""

from __future__ import annotations

from typing import Any


def named_to_positional_binds(sql: str, binds: dict) -> tuple[str, list]:
    """Translate SQLAlchemy ``:name`` placeholders to DuckDB ``?``.

    DuckDB binds parameters positionally with ``?`` (or ``$1``,
    ``$2``, ...); SQLAlchemy text uses ``:name``. Most call sites
    in this repo built SQL for the Postgres engine and passed a
    dict of named binds. This helper lets a caller migrate
    without rewriting every f-string: pass the ``:name`` SQL +
    bind dict, get back the ``?``-form SQL + positional list.

    The walk is literal-aware: tokens that match ``:name`` inside
    a single- or double-quoted SQL string literal are NOT
    substituted, so an interval literal like ``INTERVAL '1:30:00'``
    or a string-literal-with-a-colon stays intact. Doubling a
    quote escapes it (SQL convention) — the walker handles
    ``''`` inside a `'...'` span and ``""`` inside a `"..."` span.

    A name that appears twice produces two slots in the list,
    each with the same value, so the SQL stays valid even if it
    references the same parameter multiple times. Names absent
    from ``binds`` raise ``KeyError`` so a missing bind surfaces
    here instead of as an obscure DuckDB error."""
    out_params: list[Any] = []
    out_chars: list[str] = []
    i = 0
    n = len(sql)

    while i < n:
        ch = sql[i]
        # String literals: copy through. Doubled-quote escape
        # (SQL convention: '' inside '...' or "" inside "...")
        # is handled by consuming both quotes as part of the
        # literal so the walker doesn't terminate early.
        if ch in ("'", '"'):
            quote = ch
            out_chars.append(ch)
            i += 1
            while i < n:
                cur = sql[i]
                if cur == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        # Doubled-quote escape; copy both chars
                        # and stay inside the literal.
                        out_chars.append(cur)
                        out_chars.append(cur)
                        i += 2
                        continue
                    out_chars.append(cur)
                    i += 1
                    break
                out_chars.append(cur)
                i += 1
            continue

        # ``:name`` placeholder OUTSIDE a literal.
        if ch == ":" and i + 1 < n:
            j = i + 1
            first = sql[j]
            if first == "_" or first.isalpha():
                k = j + 1
                while k < n and (sql[k] == "_" or sql[k].isalnum()):
                    k += 1
                name = sql[j:k]
                if name not in binds:
                    raise KeyError(f"missing bind for :{name} in SQL")
                out_params.append(binds[name])
                out_chars.append("?")
                i = k
                continue

        out_chars.append(ch)
        i += 1

    return "".join(out_chars), out_params
