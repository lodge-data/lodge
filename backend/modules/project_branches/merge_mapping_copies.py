"""Keep mappings on branch table copies out of Main until their lineage can move."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlmodel import Session, col, select

from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.tables.tabular_ontology import TabularOntologyMapping


def refuse_mapping_on_working_table(
    session: Session, branch: ProjectBranch, mapping_ids: Sequence[uuid.UUID]
) -> None:
    if not mapping_ids:
        return
    table_ids = session.exec(
        select(TabularOntologyMapping.datatable_id)
        .where(col(TabularOntologyMapping.id).in_(mapping_ids))
        .where(TabularOntologyMapping.project_id == branch.project_id)
        .where(TabularOntologyMapping.tenant_id == branch.tenant_id)
    ).all()
    if not table_ids:
        return
    copies = session.exec(
        select(ProjectBranchChange.resource_id)
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(ProjectBranchChange.project_id == branch.project_id)
        .where(ProjectBranchChange.resource_kind == "datatable")
        .where(col(ProjectBranchChange.resource_id).in_(table_ids))
        .where(ProjectBranchChange.resource_id != ProjectBranchChange.logical_resource_id)
    ).first()
    if copies is not None:
        raise ValueError(
            "A committed mapping uses a branch table copy and cannot be safely merged. "
            "Leave that mapping out and create an approved replacement on Main."
        )
