"""Promote a merging branch's canonical property definitions onto Main.

``ontology_property_definitions`` is the project's property vocabulary: one row
per name, created on first use by whatever first writes the property (type
editing, a mapping's materialization, a writeback, geo binding, an alias bind).
Property values and type definitions refer to a definition by NAME, not by id,
and the typed-value sync, facets and property filters skip a name that has no
definition. So a branch that materializes a mapping with forty new properties
creates forty definitions no one ever edited by hand; the values reach Main
with the merge, and before this module the definitions were purged, leaving
Main with values no filter could see.

Why every branch definition is promoted rather than only committed ones: the
definitions are side effects of the work being merged, not reviewed resources,
and the ledger has never recorded them, so nothing in a commit could name
them. They are additive and bounded by the branch's own vocabulary.

A definition whose name Main has since defined is adopted, not duplicated: the
branch's surface aliases, value aliases and enum values are added to Main's
row and the branch row is dropped. Main keeps its own value type and, for a
value alias both sides map differently, its own canonical value -- Main's data
was already normalized with it.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause, owned_by_clause
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.project_branches import ProjectBranch


def promote_property_definitions(session: Session, branch: ProjectBranch) -> int:
    """Move the branch's property definitions to Main; return how many moved."""

    branch_rows = list(
        session.exec(
            select(OntologyPropertyDefinition)
            .where(OntologyPropertyDefinition.project_id == branch.project_id)
            .where(owned_by_clause(OntologyPropertyDefinition, branch.id))
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    if not branch_rows:
        return 0
    main_by_key: dict[tuple[uuid.UUID | None, str], OntologyPropertyDefinition] = {
        (row.tenant_id, row.name): row
        for row in session.exec(
            select(OntologyPropertyDefinition)
            .where(OntologyPropertyDefinition.project_id == branch.project_id)
            .where(main_owned_clause(OntologyPropertyDefinition))
            .where(col(OntologyPropertyDefinition.name).in_({row.name for row in branch_rows}))
            .execution_options(include_all_project_branches=True)
        ).all()
    }
    for row in branch_rows:
        main = main_by_key.get((row.tenant_id, row.name))
        if main is None:
            row.project_branch_id = None
            session.add(row)
            continue
        main.aliases = _union(main.aliases, row.aliases)
        main.enum_values = _union(main.enum_values, row.enum_values)
        main.value_aliases = {**(row.value_aliases or {}), **(main.value_aliases or {})}
        main.display_name = main.display_name or row.display_name
        main.description = main.description or row.description
        session.add(main)
        session.delete(row)
    session.flush()
    return len(branch_rows)


def _union(main: list[Any] | None, branch: list[Any] | None) -> list[Any]:
    merged = list(main or [])
    merged.extend(value for value in branch or [] if value not in merged)
    return merged


__all__ = ["promote_property_definitions"]
