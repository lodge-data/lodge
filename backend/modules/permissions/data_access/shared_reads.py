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


def only_private_items_hidden(session: Session, project_id: uuid.UUID) -> bool:
    """Whether all the caller misses is whole items shared with someone else.

    Row security hides such an item and everything in it, so the caller's own
    connection cannot return any of it. True as well when nothing is missing. An
    item the caller may read but not edit, a restricted field and a withheld
    operation all answer false.
    """
    return bool(
        session.execute(
            text("SELECT lodge_project_hides_only_private_items(:project)"),
            {"project": project_id},
        ).scalar_one()
    )
