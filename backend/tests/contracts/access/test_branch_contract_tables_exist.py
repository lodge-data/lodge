"""Every table the branch contract names has to exist in the database.

A project-branch merge walks the contract's table lists to decide what may
cross into Main. When a name in those lists has no table behind it, the walk
issues SQL against a relation that is not there and the merge dies with
``relation "..." does not exist`` -- not for the branch being merged, but for
every merge in the product.

That is what happened to ``document_templates``: migration 0309 dropped the
table while the model, its API module, and this contract entry stayed behind.
The gap sat undetected because nothing compared the contract against the
schema, and it surfaced only as a merge failure with no obvious connection to
a migration seven hundred revisions earlier.
"""

from __future__ import annotations

import pytest
from sqlalchemy import inspect
from sqlmodel import Session

from backend.core.project_branches.contract import (
    BRANCH_CONTROL_PROJECT_TABLES,
    BRANCH_SCOPED_PROJECT_CHILD_TABLES,
    EXACT_BRANCH_SCOPE_TABLES,
    MAIN_ONLY_POLYMORPHIC_ASSET_TABLES,
    MAIN_ONLY_PROJECT_CHILD_TABLES,
    MAIN_ONLY_PROJECT_TABLES,
)

pytestmark = pytest.mark.integration


def _contract_tables() -> dict[str, list[str]]:
    """Every table name the branch contract commits to, by the list naming it."""
    return {
        "MAIN_ONLY_PROJECT_TABLES": sorted(MAIN_ONLY_PROJECT_TABLES),
        "MAIN_ONLY_PROJECT_CHILD_TABLES": sorted(MAIN_ONLY_PROJECT_CHILD_TABLES),
        "BRANCH_SCOPED_PROJECT_CHILD_TABLES": sorted(BRANCH_SCOPED_PROJECT_CHILD_TABLES),
        "MAIN_ONLY_POLYMORPHIC_ASSET_TABLES": sorted(MAIN_ONLY_POLYMORPHIC_ASSET_TABLES),
        "BRANCH_CONTROL_PROJECT_TABLES": sorted(BRANCH_CONTROL_PROJECT_TABLES),
        "EXACT_BRANCH_SCOPE_TABLES": sorted(EXACT_BRANCH_SCOPE_TABLES),
    }


def test_every_contract_table_exists_in_the_schema(db_session: Session) -> None:
    """Checked against the live schema rather than model metadata.

    A dropped table with a surviving model is exactly the failure here, so
    asking the metadata would have agreed with the contract and missed it.
    The test database is built from the migrations, so this compares the
    contract against what the migrations actually leave behind.
    """
    present = set(inspect(db_session.get_bind()).get_table_names())

    missing: list[str] = []
    for list_name, tables in _contract_tables().items():
        for table in tables:
            if table not in present:
                missing.append(f"{list_name} -> {table}")

    assert not missing, (
        "The branch contract names tables that do not exist. A project-branch "
        "merge walks these lists, so every merge in the product fails with "
        'relation "..." does not exist until the entry is removed or the table '
        f"is restored: {missing}"
    )
