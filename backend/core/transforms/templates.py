"""Transform template library.

Curated starter recipes operators clone into their projects when
authoring a new transform. Each template is a real, runnable
:class:`Transform` body — the instantiation endpoint copies the
``source_code`` + ``inputs`` schema verbatim and the operator
adapts as needed.

Why a code-defined registry vs a DB table:

- Templates are platform-curated content, not user data — the
  source-of-truth lives in version control with the rest of the
  application code. Operators don't edit templates; they fork
  copies into their projects via the instantiation endpoint.
- Adding / removing / refining a template is a code change with
  the usual PR review — never a runtime mutation that could
  drift between environments.
- No migration overhead. Adding a template is appending to
  ``_TEMPLATES``; the API picks it up on the next request.

Each template's ``source_code`` is byte-for-byte what the
executor receives at run time — so the same gates that guard
operator-authored transforms also guard templates:
SQL-kind templates pass the strict-SELECT + cross-project + dangerous-
keyword checks at execution time, Python-kind templates land
in the same sandboxed subprocess.

Categories represent the "what is this for?" dimension —
operators browsing the library filter by category, then by
kind. Categories are a closed set of strings (not an enum)
so a future template ships without an enum migration; the
listing endpoint groups by whatever string a template
declares.
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class TransformTemplate:
    """Static description of one starter recipe.

    ``id`` is the stable URL-safe slug — never rename a shipped
    template's id (the instantiation endpoint and any saved-
    bookmarks downstream key off this); add a new template and
    deprecate the old via the ``deprecated`` flag instead.
    ``deprecated`` rows are excluded from the list endpoint by
    default but can be instantiated by operators who already
    have the id (so in-flight bookmarks don't 404).

    ``default_inputs`` is the schema the template expects the
    operator to bind. Each entry has the same shape as
    ``Transform.inputs`` (``{"kind", "id", "name"}``) but ``id``
    is left as ``"<replace-with-datatable-id>"`` placeholder —
    the operator pastes a real DataTable id from their project
    after instantiation.
    """

    id: str
    title: str
    description: str
    category: str
    kind: str  # sql / python — matches TransformKind
    source_code: str
    default_inputs: tuple[dict[str, str], ...] = ()
    deprecated: bool = False


# Helper — every template's default_inputs entry uses the same
# placeholder id so operators see a consistent "fill this in"
# affordance after instantiation.
_PLACEHOLDER_ID = "<replace-with-datatable-id>"


def _input_slot(name: str, sql_placeholder: Optional[str] = None) -> dict[str, str]:
    """Build one input-slot descriptor.

    ``sql_placeholder`` is the literal string that appears
    inside double-quotes in the template's source_code (e.g.
    ``<replace-with-input-pg-table-name>``). When present, the
    instantiation endpoint replaces it with the real
    ``pg_table_name`` of whatever DataTable the operator
    binds to this slot. Python templates omit it
    because their executor resolves inputs by slot name at
    runtime, not by embedding table names in source.
    """
    slot: dict[str, str] = {"kind": "datatable", "id": _PLACEHOLDER_ID, "name": name}
    if sql_placeholder is not None:
        slot["sql_placeholder"] = sql_placeholder
    return slot


# ---------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------

_DEDUP_BY_COLUMN_SQL = textwrap.dedent(
    """\
    -- Deduplicate rows by a key column, keeping the most recent
    -- (highest ``ordinal``) row per group. Replace ``id_column``
    -- with the column you want to dedupe by, and ``ordinal`` with
    -- the column that picks which row wins (created_at, version,
    -- score, etc).
    --
    -- The CTE pattern: number rows per group ordered by the
    -- tiebreaker, then keep only rank=1.
    WITH ranked AS (
        SELECT
            *,
            ROW_NUMBER() OVER (
                PARTITION BY id_column
                ORDER BY ordinal DESC
            ) AS rk
        FROM "<replace-with-input-pg-table-name>"
    )
    SELECT *
    FROM ranked
    WHERE rk = 1
    """
)


_FILTER_AND_AGGREGATE_SQL = textwrap.dedent(
    """\
    -- Filter rows by a predicate and aggregate counts/sums per
    -- group. Replace ``status_column`` + the WHERE clause + the
    -- aggregate column to fit your shape.
    SELECT
        category_column,
        COUNT(*) AS row_count,
        SUM(value_column) AS total_value
    FROM "<replace-with-input-pg-table-name>"
    WHERE status_column = 'active'
    GROUP BY category_column
    ORDER BY row_count DESC
    """
)


_INNER_JOIN_TWO_TABLES_SQL = textwrap.dedent(
    """\
    -- Inner-join two upstream tables on a shared key. Both
    -- inputs must live in the SAME project (the executor's
    -- cross-project guard rejects otherwise).
    --
    -- Replace ``join_key`` with your common column. Both
    -- pg_table_name placeholders need the operator's actual
    -- backing table names — find them in the DataTable info
    -- pages for each input.
    SELECT
        a.*,
        b.label AS b_label,
        b.value AS b_value
    FROM "<replace-with-LEFT-input-pg-table-name>" AS a
    INNER JOIN "<replace-with-RIGHT-input-pg-table-name>" AS b
        ON a.join_key = b.join_key
    """
)


_COLUMN_NORMALIZE_PYTHON = textwrap.dedent(
    """\
    # Normalize column names + strip whitespace from string
    # columns. Output preserves all rows; only the column shape
    # changes. Useful as a first-pass cleanup before downstream
    # transforms that depend on consistent column names.

    def transform(inputs):
        df = inputs["src"].copy()

        # Lowercase + replace spaces / hyphens / dots with underscores.
        df.columns = [
            c.strip().lower().replace(" ", "_").replace("-", "_").replace(".", "_")
            for c in df.columns
        ]

        # Strip whitespace from every text column.
        for col in df.select_dtypes(include="object").columns:
            df[col] = df[col].astype(str).str.strip()

        return df
    """
)


_FUZZY_ENTITY_MATCH_PYTHON = textwrap.dedent(
    """\
    # Fuzzy-match entities across two upstream tables using
    # Python stdlib ``difflib.SequenceMatcher``. For each row in
    # ``inputs["left"]``, find the best-scoring row in
    # ``inputs["right"]`` whose match ratio meets ``THRESHOLD``.
    # Output is a one-row-per-left-input table with the matched
    # right side and the similarity score.
    #
    # Tweak THRESHOLD (0.0–1.0) for your data quality. 0.85 is
    # conservative; lower for noisier data. Both inputs need a
    # ``name`` column — rename via the column-normalize template
    # first if your shape differs.

    THRESHOLD = 0.85


    def transform(inputs):
        from difflib import SequenceMatcher

        import pandas as pd

        left = inputs["left"]
        right = inputs["right"]

        rows = []
        for _, lrow in left.iterrows():
            lname = str(lrow["name"])
            best_score = 0.0
            best_right = None
            for _, rrow in right.iterrows():
                rname = str(rrow["name"])
                score = SequenceMatcher(None, lname, rname).ratio()
                if score > best_score:
                    best_score = score
                    best_right = rrow
            if best_right is not None and best_score >= THRESHOLD:
                rows.append(
                    {
                        "left_name": lname,
                        "right_name": str(best_right["name"]),
                        "similarity": round(best_score, 4),
                    }
                )

        return pd.DataFrame(rows)
    """
)


_TEMPLATES: tuple[TransformTemplate, ...] = (
    TransformTemplate(
        id="dedup-by-column",
        title="Deduplicate by column",
        description=(
            "Keep one row per duplicate group, picking the winner via a "
            "tiebreaker column (highest ``ordinal``). Standard "
            "ROW_NUMBER + PARTITION BY pattern."
        ),
        category="deduplication",
        kind="sql",
        source_code=_DEDUP_BY_COLUMN_SQL,
        default_inputs=(_input_slot("src", sql_placeholder="<replace-with-input-pg-table-name>"),),
    ),
    TransformTemplate(
        id="filter-and-aggregate",
        title="Filter then aggregate",
        description=(
            "Filter rows by a predicate and roll up counts / sums per "
            "category. Edit the WHERE clause + the aggregate columns "
            "to fit your shape."
        ),
        category="aggregation",
        kind="sql",
        source_code=_FILTER_AND_AGGREGATE_SQL,
        default_inputs=(_input_slot("src", sql_placeholder="<replace-with-input-pg-table-name>"),),
    ),
    TransformTemplate(
        id="inner-join-two-tables",
        title="Inner join two tables",
        description=(
            "Inner-join two same-project DataTables on a shared key. "
            "Edit ``join_key`` and the projected columns; both "
            "upstreams must live in the SAME project."
        ),
        category="join",
        kind="sql",
        source_code=_INNER_JOIN_TWO_TABLES_SQL,
        default_inputs=(
            _input_slot("left", sql_placeholder="<replace-with-LEFT-input-pg-table-name>"),
            _input_slot("right", sql_placeholder="<replace-with-RIGHT-input-pg-table-name>"),
        ),
    ),
    TransformTemplate(
        id="column-normalize",
        title="Normalize column names + trim whitespace",
        description=(
            "Lowercase column names, replace spaces/hyphens/dots with "
            "underscores, strip whitespace from string columns. Common "
            "first-pass cleanup before downstream transforms that "
            "depend on consistent column shapes."
        ),
        category="cleanup",
        kind="python",
        source_code=_COLUMN_NORMALIZE_PYTHON,
        default_inputs=(_input_slot("src"),),
    ),
    TransformTemplate(
        id="fuzzy-entity-match",
        title="Fuzzy-match entities across two tables",
        description=(
            "For each row in ``inputs['left']``, find the best-"
            "scoring match in ``inputs['right']`` by string "
            "similarity (difflib.SequenceMatcher). Both inputs need a "
            "``name`` column. Tweak ``THRESHOLD`` for your data."
        ),
        category="entity_resolution",
        kind="python",
        source_code=_FUZZY_ENTITY_MATCH_PYTHON,
        default_inputs=(_input_slot("left"), _input_slot("right")),
    ),
)


_BY_ID: dict[str, TransformTemplate] = {t.id: t for t in _TEMPLATES}


def list_templates(*, include_deprecated: bool = False) -> tuple[TransformTemplate, ...]:
    """All templates, declaration order. Deprecated templates
    are excluded by default — they remain accessible via
    :func:`get_template` so in-flight bookmarks resolve, but
    don't surface in browsing."""
    if include_deprecated:
        return _TEMPLATES
    return tuple(t for t in _TEMPLATES if not t.deprecated)


def get_template(template_id: str) -> Optional[TransformTemplate]:
    """Single template by id, or ``None`` if unknown.
    Deprecated templates are returned (the caller may have a
    saved id from before the deprecation)."""
    return _BY_ID.get(template_id)


__all__ = [
    "TransformTemplate",
    "get_template",
    "list_templates",
]
