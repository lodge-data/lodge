from __future__ import annotations

from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform


def seed_workspace_assets(session: Session, project: Project) -> None:
    session.add(
        Entity(
            project_id=project.id,
            entity_type="person",
            canonical_name="Alice",
            mention_count=7,
        )
    )
    session.add(
        Document(
            project_id=project.id,
            title="interview-01.txt",
            source_path="/seed/interview-01.txt",
            chunk_count=3,
        )
    )
    session.add(
        DataTable(
            project_id=project.id,
            display_name="survey",
            pg_table_name=f"data_{project.id.hex[:8]}_survey",
            row_count=100,
        )
    )
    session.add(
        Transform(
            project_id=project.id,
            display_name="clean survey",
            kind="sql",
            source_code="select * from survey",
            inputs=[],
        )
    )
    session.commit()
