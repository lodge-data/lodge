"""Shared results are reusable only by a principal cleared for every input."""

import uuid

from sqlalchemy import text
from sqlmodel import Session


def unrestricted_project_access(session: Session, project_id: uuid.UUID) -> bool:
    return bool(
        session.execute(
            text("SELECT lodge_project_unrestricted_access(:project)"), {"project": project_id}
        ).scalar_one()
    )
