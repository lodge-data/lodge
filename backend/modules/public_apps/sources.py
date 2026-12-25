"""The source projects of a published app: declared by its publisher, decided by their owners.

A published app (a hosted publication, or an external ``lapp_`` registration)
reads the project it was published from. Its publisher or registrant may also
declare other projects of the same tenant as *sources*. A declaration is a
request and reads nothing until the source project's managers approve it, and
it stops reading the moment they revoke it, the publisher loses read on the
source, or the publication stops being live. Postgres makes the same decision
for every record read (``lodge_viewer_source_projects`` in the project-read
policy), so the application never has to be right on its own.

This module holds the rules; the routes check the callers' capabilities and
pass in what they may read.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.utils.datetime import utc_now
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.workspaces.app_publication_sources import (
    SOURCE_APPROVED,
    SOURCE_PENDING,
    SOURCE_REVOKED,
    PublicationSourceProject,
)
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.models.workspaces.public_app_access import ExternalApp
from backend.modules.compliance.policy import (
    PublicReleaseForbiddenError,
    assert_project_publicly_releasable,
    publicly_releasable_projects,
)

#: More than any app reads; a declaration beyond it is refused.
MAX_SOURCE_PROJECTS = 20


class SourceProjectRefused(ValueError):
    """A declaration or decision that cannot stand. The message is safe to show the caller."""


APP_HOSTED = "hosted"
APP_EXTERNAL = "external"


@dataclass(frozen=True)
class SourceOwner:
    """The app that declares sources: a hosted publication or an external registration."""

    kind: str
    id: uuid.UUID
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None

    @property
    def column(self) -> Any:
        return (
            col(PublicationSourceProject.publication_id)
            if self.kind == APP_HOSTED
            else col(PublicationSourceProject.external_app_id)
        )

    @property
    def publication_id(self) -> uuid.UUID | None:
        return self.id if self.kind == APP_HOSTED else None

    @property
    def external_app_id(self) -> uuid.UUID | None:
        return self.id if self.kind == APP_EXTERNAL else None


def hosted_owner(publication: PublicAppPublication) -> SourceOwner:
    return SourceOwner(APP_HOSTED, publication.id, publication.project_id, publication.tenant_id)


def external_owner(app: ExternalApp) -> SourceOwner:
    return SourceOwner(APP_EXTERNAL, app.id, app.project_id, app.tenant_id)


@dataclass(frozen=True)
class SourceRequest:
    """One app's request to read a project, as that project's managers see it."""

    id: uuid.UUID
    status: str
    #: ``hosted`` (a published App Workspace) or ``external`` (a registered lapp_ app).
    app_kind: str
    #: The publication's id, or the external app registration's id.
    app_id: uuid.UUID
    #: The hosted app's workspace; ``None`` for an external app.
    app_workspace_id: uuid.UUID | None
    app_name: str
    home_project_id: uuid.UUID
    #: ``None`` when the caller may not see the project the app was published from.
    home_project_name: str | None
    requested_by: uuid.UUID | None
    requested_by_name: str | None
    requested_at: datetime
    approved_at: datetime | None
    revoked_at: datetime | None


def approved_source_projects(
    session: Session,
    *,
    publication_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> tuple[uuid.UUID, ...]:
    """The source projects an app reads right now, as Postgres decides them.

    ``publication_id`` is the hosted publication's id or the external app
    registration's id: the database function resolves either from the stamp.

    The database function reads the publication from the transaction's stamp, so
    this asks it as an anonymous reader of that publication. What it returns is
    what row-level security admits for every viewer of the app, and nothing here
    re-derives it.
    """
    reader = AccessPrincipal(
        "public_app",
        f"public-app:{publication_id}",
        viewer_project_id=project_id,
        viewer_publication_id=publication_id,
    )
    with tenant_scope(tenant_id), principal_scope(reader):
        rows = session.execute(
            text("SELECT project_id FROM public.lodge_viewer_source_projects() AS s(project_id)")
        ).scalars()
        return tuple(sorted(rows))


def live_source_projects(
    session: Session,
    *,
    app_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> tuple[uuid.UUID, ...]:
    """The sources an app reads on a request: approved ones that may still be released.

    A source flagged (FERPA, restricted export class) after it was approved stops
    serving at once, like the app's own project.
    """
    with tenant_scope(tenant_id):
        approved = approved_source_projects(
            session, publication_id=app_id, project_id=project_id, tenant_id=tenant_id
        )
        releasable = publicly_releasable_projects(session, approved)
    return tuple(source for source in approved if source in releasable)


def may_be_released(session: Session, project_id: uuid.UUID) -> bool:
    """Whether the project may be read through a public app at all (no FERPA flag, no
    restricted export classification), the rule publishing applies to a publication's own."""
    try:
        assert_project_publicly_releasable(session, project_id)
    except PublicReleaseForbiddenError:
        return False
    return True


def app_sources(session: Session, owner: SourceOwner) -> list[PublicationSourceProject]:
    return list(
        session.scalars(
            select(PublicationSourceProject)
            .where(owner.column == owner.id)
            .order_by(col(PublicationSourceProject.created_at), col(PublicationSourceProject.id))
        )
    )


def declare_sources(
    session: Session,
    *,
    owner: SourceOwner,
    requested: Sequence[uuid.UUID],
    actor_id: uuid.UUID,
    can_read: Callable[[uuid.UUID], bool],
) -> tuple[list[PublicationSourceProject], list[PublicationSourceProject]]:
    """Make the app's sources exactly ``requested``; return (changed, removed) rows.

    Every listed project must be a project of the publication's tenant that the
    publisher (``can_read``) reads, whether it is new or already declared. A new
    one is pending. One already approved stays approved and is now backed by this
    publisher, and one a project's managers revoked becomes pending again: the
    publisher may ask once more, only they can say yes. A project left out is
    removed, whatever its status. A source the caller cannot name and one that
    does not exist are refused with the same message.
    """
    wanted = list(dict.fromkeys(requested))
    if len(wanted) > MAX_SOURCE_PROJECTS:
        raise SourceProjectRefused(
            f"An app can read at most {MAX_SOURCE_PROJECTS} source projects."
        )
    if owner.project_id in wanted:
        raise SourceProjectRefused("The app already reads the project it was published from.")
    for project_id in wanted:
        project = session.get(Project, project_id)
        if project is None or project.tenant_id != owner.tenant_id or not can_read(project_id):
            raise SourceProjectRefused(
                "A source project must be a project you can read in this app's organization."
            )
        if not may_be_released(session, project_id):
            raise SourceProjectRefused("This project's data may not be released publicly.")
    existing = {row.source_project_id: row for row in app_sources(session, owner)}
    changed: list[PublicationSourceProject] = []
    removed: list[PublicationSourceProject] = []
    for project_id, gone in existing.items():
        if project_id not in wanted:
            removed.append(gone)
            session.delete(gone)
    now = utc_now()
    for project_id in wanted:
        current = existing.get(project_id)
        if current is None:
            row = PublicationSourceProject(
                tenant_id=owner.tenant_id,
                publication_id=owner.publication_id,
                external_app_id=owner.external_app_id,
                source_project_id=project_id,
                status=SOURCE_PENDING,
                added_by=actor_id,
            )
            changed.append(row)
        else:
            row = current
            if row.status == SOURCE_REVOKED:
                row.status = SOURCE_PENDING
                row.revoked_at = None
                row.revoked_by = None
                row.added_by = actor_id
                changed.append(row)
            elif row.added_by != actor_id:
                row.added_by = actor_id
                row.updated_at = now
        session.add(row)
    session.flush()
    return changed, removed


def project_requests(
    session: Session, project_id: uuid.UUID, *, statuses: Iterable[str] | None = None
) -> list[SourceRequest]:
    """The live apps (hosted or external) that ask to read ``project_id``, oldest first.

    A hosted app whose workspace is archived is dead and is not listed."""
    found: list[SourceRequest] = []
    hosted = (
        select(PublicationSourceProject, PublicAppPublication, Project, User)
        .join(
            PublicAppPublication,
            col(PublicAppPublication.id) == col(PublicationSourceProject.publication_id),
        )
        .outerjoin(Project, col(Project.id) == col(PublicAppPublication.project_id))
        .outerjoin(User, col(User.id) == col(PublicationSourceProject.added_by))
        .where(
            col(PublicationSourceProject.source_project_id) == project_id,
            col(PublicAppPublication.revoked_at).is_(None),
            func.lodge_publication_is_live(col(PublicAppPublication.id)),
        )
    )
    external = (
        select(PublicationSourceProject, ExternalApp, Project, User)
        .join(
            ExternalApp,
            col(ExternalApp.id) == col(PublicationSourceProject.external_app_id),
        )
        .outerjoin(Project, col(Project.id) == col(ExternalApp.project_id))
        .outerjoin(User, col(User.id) == col(PublicationSourceProject.added_by))
        .where(
            col(PublicationSourceProject.source_project_id) == project_id,
            col(ExternalApp.revoked_at).is_(None),
        )
    )
    if statuses is not None:
        listed = list(statuses)
        hosted = hosted.where(col(PublicationSourceProject.status).in_(listed))
        external = external.where(col(PublicationSourceProject.status).in_(listed))
    for row, publication, home, person in session.execute(hosted).all():
        found.append(
            _request(
                row,
                kind=APP_HOSTED,
                app_id=publication.id,
                workspace=publication.app_workspace_id,
                name=publication.display_name,
                home_id=publication.project_id,
                home=home,
                person=person,
            )
        )
    for row, app, home, person in session.execute(external).all():
        found.append(
            _request(
                row,
                kind=APP_EXTERNAL,
                app_id=app.id,
                workspace=None,
                name=app.name,
                home_id=app.project_id,
                home=home,
                person=person,
            )
        )
    return sorted(found, key=lambda request: (request.requested_at, str(request.id)))


def _request(
    row: PublicationSourceProject,
    *,
    kind: str,
    app_id: uuid.UUID,
    workspace: uuid.UUID | None,
    name: str,
    home_id: uuid.UUID,
    home: Project | None,
    person: User | None,
) -> SourceRequest:
    return SourceRequest(
        id=row.id,
        status=row.status,
        app_kind=kind,
        app_id=app_id,
        app_workspace_id=workspace,
        app_name=name,
        home_project_id=home_id,
        home_project_name=home.name if home is not None else None,
        requested_by=row.added_by,
        requested_by_name=person.display_name if person is not None else None,
        requested_at=row.created_at,
        approved_at=row.approved_at,
        revoked_at=row.revoked_at,
    )


def request_for_update(
    session: Session, project_id: uuid.UUID, request_id: uuid.UUID
) -> PublicationSourceProject | None:
    """A request to read ``project_id`` whose app is live, locked for a decision."""
    row = session.scalar(
        select(PublicationSourceProject)
        .where(
            col(PublicationSourceProject.id) == request_id,
            col(PublicationSourceProject.source_project_id) == project_id,
        )
        .with_for_update()
    )
    if row is None:
        return None
    if row.publication_id is not None:
        # Asked of the database, not read through the workspace: this caller manages
        # the source project and need not read the project the app was published from.
        live = bool(session.scalar(select(func.lodge_publication_is_live(row.publication_id))))
    else:
        app = session.get(ExternalApp, row.external_app_id)
        live = app is not None and app.revoked_at is None
    return row if live else None


def approve_source(
    session: Session,
    row: PublicationSourceProject,
    *,
    actor_id: uuid.UUID,
    publisher_reads: Callable[[uuid.UUID], bool],
) -> None:
    """Let the app read the project. Only a pending request can be approved."""
    if row.status != SOURCE_PENDING:
        raise SourceProjectRefused(f"This request is already {row.status}.")
    if row.added_by is None or not publisher_reads(row.added_by):
        raise SourceProjectRefused(
            "The person who published this app can no longer read this project."
        )
    if not may_be_released(session, row.source_project_id):
        raise SourceProjectRefused("This project's data may not be released publicly.")
    row.status = SOURCE_APPROVED
    row.approved_by = actor_id
    row.approved_at = utc_now()
    session.add(row)
    session.flush()


def revoke_source(session: Session, row: PublicationSourceProject, *, actor_id: uuid.UUID) -> None:
    """Stop the app reading the project, or refuse a pending request. Effective on the next read."""
    if row.status == SOURCE_REVOKED:
        raise SourceProjectRefused("This request is already revoked.")
    row.status = SOURCE_REVOKED
    row.approved_by = None
    row.approved_at = None
    row.revoked_by = actor_id
    row.revoked_at = utc_now()
    session.add(row)
    session.flush()


__all__ = [
    "MAX_SOURCE_PROJECTS",
    "APP_EXTERNAL",
    "APP_HOSTED",
    "SourceOwner",
    "SourceProjectRefused",
    "SourceRequest",
    "approve_source",
    "approved_source_projects",
    "live_source_projects",
    "declare_sources",
    "may_be_released",
    "project_requests",
    "app_sources",
    "external_owner",
    "hosted_owner",
    "request_for_update",
    "revoke_source",
]
