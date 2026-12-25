"""Every fact of a committed working copy follows the copy's edit into Main.

A layered merge evicts each copy-on-write working copy to the residual branch
and applies its edit to the logical Main row. A fact column that follows an
entity or relationship and is missing from ``REBASED_FACTS`` is evicted with the
copy instead, so Main silently loses that fact. A merge
once lost the tabular contributions of every copied team that way, and every
later run of a mapping that targets those teams dropped its relationships to
them.
"""

from __future__ import annotations

from sqlmodel import SQLModel

from backend.models.registry import register_models
from backend.modules.project_branches.merge_layered_plan import (
    REBASED_COLUMNS,
    REBASED_FACTS,
    fact_columns,
)


def test_every_fact_column_of_a_working_copy_is_rebased() -> None:
    register_models()
    followed = {(column.table, column.column) for column in fact_columns()}
    assert followed - REBASED_COLUMNS == set(), "facts a merge would evict with their copy"
    assert REBASED_COLUMNS - followed == set(), "rebased columns that follow no graph row"


def test_every_twin_key_names_real_columns() -> None:
    register_models()
    for fact in REBASED_FACTS:
        columns = SQLModel.metadata.tables[fact.table].c
        assert fact.column in columns, fact
        for name in fact.twin or ():
            assert name in columns, (fact, name)
