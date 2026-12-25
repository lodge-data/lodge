"""The records that represent whoever a request runs as, view-as included.

An app personalizes from these ("my athletes" are the athletes the viewer's
own staff record manages). Outside view-as they are the caller's own links.
Viewing as someone answers for the viewed subject and never for the
administrator: a real person's or guest's own links, or the records a
hypothetical subject was given. The ids are candidates only; callers keep the
ones the caller may read.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.view_as_context import active_view_as
from backend.models.access.view_as import AccessViewSession
from backend.modules.permissions.data_access.viewer_links import stamped_linked_entity_ids
from backend.modules.permissions.view_as.invited import first_sign_in_entity_ids, invited_guest
from backend.modules.permissions.view_as.subjects import Subject
from backend.modules.permissions.view_as.visibility import PRINCIPAL_KINDS


def own_linked_entity_ids(session: Session, project_id: uuid.UUID) -> list[uuid.UUID]:
    """The ids of the records linked to whoever this request runs as, in id order."""
    view = active_view_as()
    if view is None:
        return stamped_linked_entity_ids(session, project_id)
    if view.project_id != project_id:
        return []
    row = session.get(AccessViewSession, view.session_id)
    if row is None:
        return []
    subject = Subject.of(row)
    if subject.hypothetical:
        return sorted(set(subject.entity_ids), key=str)
    invited = invited_guest(session, subject)
    if invited is not None:
        return first_sign_in_entity_ids(session, project_id, invited)
    # The session's own id is nobody's, so the viewed person's links are read
    # as that person, for this one statement, through the own-links function.
    viewed = AccessPrincipal(
        PRINCIPAL_KINDS[subject.kind], str(subject.subject_id), viewer_project_id=project_id
    )
    with principal_scope(viewed):
        return stamped_linked_entity_ids(session, project_id)


__all__ = ["own_linked_entity_ids"]
