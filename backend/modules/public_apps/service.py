"""Publish an app workspace to anonymous visitors, revoke it, and resolve its link.

Every public route resolves its link through :func:`resolve_publication` and
maps every failure to one opaque :class:`PublicAppUnavailable`, so a response
never tells an unknown link from a revoked one, a deleted app, a moved project
or a project that may no longer be released publicly.
"""

from __future__ import annotations

import gzip
import hashlib
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_visibility import is_main_owned
from backend.core.utils.datetime import utc_now
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_publications import PublicAppBundle, PublicAppPublication
from backend.models.workspaces.public_app_access import PublicAppAccessPolicy
from backend.modules.app_workspaces.locking import lock_visible_app_workspace
from backend.modules.assets.types import AssetKind
from backend.modules.compliance.policy import (
    PublicReleaseForbiddenError,
    assert_project_publicly_releasable,
)
from backend.modules.project_branches.copy_on_write import logical_resource_ids_for_branch
from backend.modules.public_apps.access import (
    ACCESS_SIGNED_IN,
    HOSTED_DEFAULT_MODE,
    SignInPolicy,
    hosted_access_mode,
    sign_in_policy,
)
from backend.modules.public_apps.availability import binding_is_live
from backend.modules.public_apps.badge import create_badge_if_missing
from backend.modules.public_apps.content import PublicAppContent, stored_logo
from backend.modules.public_apps.sources import (
    app_sources,
    hosted_owner,
    live_source_projects,
)
from backend.modules.public_apps.tiles import parse_tile_manifest
from backend.modules.public_apps.tokens import (
    derive_token,
    digests_match,
    new_token_nonce,
    token_digest,
    well_formed,
)

if TYPE_CHECKING:
    from backend.modules.public_apps.read_types import ReadLimit


class PublicAppUnavailable(LookupError):
    """A public link that does not open an app, for any reason. Always a 404."""


class PublicationConflict(ValueError):
    """The publish request no longer matches the app it was built from."""


APP_KIND_HOSTED = "hosted"
APP_KIND_EXTERNAL = "external"


@dataclass(frozen=True)
class PublicAppScope:
    """What one public request is bound to, read once from its publication or external app."""

    #: The publication's id, or the external app's: names the app's admission
    #: lanes, its principal and its key cache.
    publication_id: uuid.UUID
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID
    display_name: str
    #: ``hosted`` (a published App Workspace bundle) or ``external`` (an app
    #: the owner builds on the SDKs, with no bundle).
    kind: str = APP_KIND_HOSTED
    #: The bundle a hosted app serves; ``None`` for an external app.
    app_workspace_id: uuid.UUID | None = None
    revision: int | None = None
    bundle_sha256: str | None = None
    #: How its users sign in; ``None`` when anyone with the link or id may read,
    #: and for guests signed in by a Lodge link (``mode`` says which).
    sign_in: SignInPolicy | None = None
    #: ``link``, ``signed_in``, ``guest_link`` or ``organization`` (the default).
    mode: str = HOSTED_DEFAULT_MODE
    #: The app workspace's name, shown on the hosted sign-in page.
    app_name: str = ""
    #: Declared tile audiences, ``{tile id: [audience keys]}``.
    tiles: dict[str, list[str]] = field(default_factory=dict)
    #: The other projects this publication reads right now: the sources their
    #: owners approved and whose publisher still reads them, as Postgres decides
    #: it (``sources.approved_source_projects``).
    source_project_ids: tuple[uuid.UUID, ...] = ()
    #: The entity types a visitor nobody signed in is answered for; ``None``: every type.
    read_entity_types: tuple[str, ...] | None = None

    @property
    def source_publication_id(self) -> uuid.UUID:
        """The id row security resolves sources from (a publication or an external app)."""
        return self.publication_id


def check_release(
    session: Session, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None, access: Any
) -> None:
    """Refuse an app whose project, tenant or access policy no longer agree, or
    whose project may no longer be released publicly."""

    if access is not None and (access.tenant_id != tenant_id or access.project_id != project_id):
        raise PublicAppUnavailable("access policy binding changed")
    project = session.get(Project, project_id)
    if project is None or project.tenant_id != tenant_id:
        raise PublicAppUnavailable("project binding changed")
    try:
        # Checked on every request, so a project flagged after publishing stops
        # serving at once.
        assert_project_publicly_releasable(session, project_id)
    except PublicReleaseForbiddenError as exc:
        raise PublicAppUnavailable(f"public release forbidden: {exc.reason}") from exc


def _publication_row(session: Session, condition: Any) -> tuple[Any, Any]:
    """The publication matching ``condition`` and its access policy, without large columns."""

    found = session.execute(
        select(PublicAppPublication, PublicAppAccessPolicy)
        .options(
            defer(PublicAppPublication.css),  # type: ignore[arg-type]
            defer(PublicAppPublication.theme),  # type: ignore[arg-type]
        )
        .outerjoin(
            PublicAppAccessPolicy,
            col(PublicAppAccessPolicy.app_workspace_id)
            == col(PublicAppPublication.app_workspace_id),
        )
        .where(condition)
    ).first()
    return (found[0], found[1]) if found is not None else (None, None)


def resolve_publication(session: Session, token: str) -> PublicAppScope:
    """The live publication ``token`` opens, or :class:`PublicAppUnavailable`.

    Runs on every public request, so it reads no large column: the app's CSS
    and theme (``publication_presentation``) and its source are left unloaded.
    """

    if not well_formed(token):
        raise PublicAppUnavailable("malformed link")
    row, access = _publication_row(
        session, col(PublicAppPublication.token_hash) == token_digest(token)
    )
    if row is None or not digests_match(row.token_hash, token):
        raise PublicAppUnavailable("unknown link")
    return _live_scope(session, row, access)


def resolve_publication_by_id(session: Session, publication_id: uuid.UUID) -> PublicAppScope:
    """The live publication ``publication_id`` names, checked exactly as a link is.

    For work the platform does on a publication's behalf with no visitor link
    in hand (warming its read cache); a visitor request always resolves its link.
    """

    row, access = _publication_row(session, col(PublicAppPublication.id) == publication_id)
    if row is None:
        raise PublicAppUnavailable("unknown publication")
    return _live_scope(session, row, access)


def _live_scope(session: Session, row: Any, access: Any) -> PublicAppScope:
    if row.revoked_at is not None:
        raise PublicAppUnavailable("revoked")
    # Resolve only the link binding before sign-in. The workspace itself is
    # read under the authenticated viewer in the request admission boundary.
    if not binding_is_live(session, publication_id=row.id, token_hash=row.token_hash):
        raise PublicAppUnavailable("app binding changed")
    with tenant_scope(row.tenant_id):
        check_release(session, project_id=row.project_id, tenant_id=row.tenant_id, access=access)
    sources = live_source_projects(
        session, app_id=row.id, project_id=row.project_id, tenant_id=row.tenant_id
    )
    return PublicAppScope(
        publication_id=row.id,
        tenant_id=row.tenant_id,
        project_id=row.project_id,
        app_workspace_id=row.app_workspace_id,
        display_name=row.display_name,
        revision=row.revision,
        bundle_sha256=row.bundle_sha256,
        sign_in=sign_in_policy(access),
        mode=hosted_access_mode(access),
        app_name=row.display_name,
        tiles={name: list(entries) for name, entries in (row.tiles or {}).items()},
        source_project_ids=sources,
        read_entity_types=(None if row.read_entity_types is None else tuple(row.read_entity_types)),
    )


def publication_embed_origins(session: Session, token: str) -> tuple[str, ...]:
    """The embed origins of a live, signed-in hosted app's link; none otherwise.

    One narrow read for the hosted page's frame policy, asked on every page
    load; serving the page's data still resolves the link in full.
    """

    if not well_formed(token):
        return ()
    origins = session.scalar(
        select(PublicAppAccessPolicy.embed_origins)
        .join(
            PublicAppPublication,
            col(PublicAppPublication.app_workspace_id)
            == col(PublicAppAccessPolicy.app_workspace_id),
        )
        .where(
            col(PublicAppPublication.token_hash) == token_digest(token),
            col(PublicAppPublication.revoked_at).is_(None),
            col(PublicAppAccessPolicy.mode) == ACCESS_SIGNED_IN,
        )
    )
    return tuple(origins or ())


def publication_presentation(
    session: Session, publication_id: uuid.UUID
) -> tuple[str, dict[str, Any], str | None]:
    """A publication's CSS, the theme its app renders with, and its sign-in logo.

    The logo is stored with the theme but only the sign-in page shows it, so it
    is handed back on its own and the theme the app renders with leaves it out.
    """

    css, stored = session.execute(
        select(PublicAppPublication.css, PublicAppPublication.theme).where(
            col(PublicAppPublication.id) == publication_id
        )
    ).one()
    theme = dict(stored or {})
    logo = stored_logo(theme)
    theme.pop("logo", None)
    return css, theme, logo


def live_publication(
    session: Session, app_workspace_id: uuid.UUID, *, for_update: bool = False
) -> PublicAppPublication | None:
    statement = select(PublicAppPublication).where(
        col(PublicAppPublication.app_workspace_id) == app_workspace_id,
        col(PublicAppPublication.revoked_at).is_(None),
    )
    return session.scalar(statement.with_for_update() if for_update else statement)


def published_app_id(session: Session, workspace: AppWorkspace) -> uuid.UUID:
    """The app whose publication ``workspace`` reads under.

    Public apps serve Main, so a branch working copy never has a publication of
    its own (``publish_app`` refuses one). Its preview still reads what the app
    reads: the publication of the Main app it is a branch of, found through the
    branch ledger. Sources, approvals and revocations stay on that one
    publication, so the copy sees each change as Main does, and merging the
    copy writes onto the same Main app. An app created on the branch maps to
    itself and has no publication until it merges and is published.
    """

    branch_id = workspace.project_branch_id
    if branch_id is None or is_main_owned(workspace, session):
        return workspace.id
    logical = logical_resource_ids_for_branch(
        session,
        branch_id=branch_id,
        project_id=workspace.project_id,
        resource_kind=AssetKind.APP_WORKSPACE.value,
        resource_ids={workspace.id},
    )
    return logical.get(workspace.id, workspace.id)


def rotate_publication_link(session: Session, app_workspace_id: uuid.UUID) -> bool:
    """Give the app's live publication a new link; the old one stops working.

    Returns whether there was a live publication to rotate. The caller commits.
    """
    publication = live_publication(session, app_workspace_id, for_update=True)
    if publication is None:
        return False
    nonce = new_token_nonce()
    publication.token_nonce = nonce
    publication.token_hash = token_digest(derive_token(publication.id, nonce))
    session.add(publication)
    session.flush()
    return True


def publication_link_token(row: PublicAppPublication) -> str | None:
    """The link of ``row``, re-derived; ``None`` if the deployment secret changed."""

    token = derive_token(row.id, row.token_nonce)
    return token if digests_match(row.token_hash, token) else None


def publish_app(
    session: Session,
    *,
    workspace: AppWorkspace,
    revision: int,
    content: PublicAppContent,
    actor_id: uuid.UUID,
) -> tuple[PublicAppPublication, bool]:
    """Serve ``content`` (compiled from ``revision``) at the app's public link.

    Returns the publication and whether it was created; republishing keeps the
    link and points it at the new bundle. The caller owns the commit.
    """

    # Serialize publication against source edits and refresh the revision
    # under the same lock used by workspace mutations.
    locked_workspace = lock_visible_app_workspace(session, workspace.id)
    if locked_workspace is None:
        raise PublicationConflict("The app is no longer available.")
    workspace = locked_workspace
    if not is_main_owned(workspace, session):
        raise PublicationConflict("Public apps serve Main. Publish the app from Main.")
    if workspace.revision != revision:
        raise PublicationConflict(
            f"The app is at revision {workspace.revision}; this build is of revision "
            f"{revision}. Build the current revision and publish again."
        )
    publication = live_publication(session, workspace.id, for_update=True)
    created = publication is None
    sha256 = hashlib.sha256(content.javascript).hexdigest()
    now = utc_now()
    if publication is None:
        publication_id = uuid.uuid4()
        nonce = new_token_nonce()
        publication = PublicAppPublication(
            id=publication_id,
            tenant_id=workspace.tenant_id,
            project_id=workspace.project_id,
            app_workspace_id=workspace.id,
            token_hash=token_digest(derive_token(publication_id, nonce)),
            token_nonce=nonce,
            display_name=workspace.name,
            revision=revision,
            bundle_sha256=sha256,
            published_at=now,
        )
        session.add(publication)
        try:
            session.flush()
        except IntegrityError as exc:
            # Another publish of the same app created its publication first.
            raise PublicationConflict("The app was published by another request. Retry.") from exc
    _store_bundle(session, publication, workspace, revision, sha256, content.javascript, actor_id)
    publication.display_name = workspace.name
    publication.revision = revision
    publication.bundle_sha256 = sha256
    publication.css = content.css
    publication.theme = content.theme
    publication.tiles = parse_tile_manifest(workspace.source_files)
    store_read_types(session, publication, workspace)
    publication.published_by = actor_id
    publication.published_at = now
    session.add(publication)
    session.flush()
    create_badge_if_missing(session, workspace)
    return publication, created


def publication_read_limit(
    session: Session, publication: PublicAppPublication | None, workspace: AppWorkspace
) -> ReadLimit:
    """The types the app's current source reads, in its project and the sources it declares.

    A source still waiting for approval counts, so the app works once it is approved;
    until then it answers nothing.
    """

    # The code scan's package reports on publications, so it imports this module.
    from backend.modules.public_apps.read_types import workspace_read_limit

    declared = [] if publication is None else app_sources(session, hosted_owner(publication))
    return workspace_read_limit(
        session,
        project_ids=(workspace.project_id, *(row.source_project_id for row in declared)),
        source_files=workspace.source_files,
    )


def store_read_types(
    session: Session, publication: PublicAppPublication, workspace: AppWorkspace
) -> None:
    """Limit the publication's open link to the types its source reads."""

    limit = publication_read_limit(session, publication, workspace)
    publication.read_entity_types = None if limit.types is None else list(limit.types)
    session.add(publication)


def _store_bundle(
    session: Session,
    publication: PublicAppPublication,
    workspace: AppWorkspace,
    revision: int,
    sha256: str,
    javascript: bytes,
    actor_id: uuid.UUID,
) -> None:
    existing = session.scalar(
        select(PublicAppBundle.id).where(
            col(PublicAppBundle.publication_id) == publication.id,
            col(PublicAppBundle.sha256) == sha256,
        )
    )
    if existing is not None:
        return
    session.add(
        PublicAppBundle(
            tenant_id=workspace.tenant_id,
            publication_id=publication.id,
            project_id=workspace.project_id,
            app_workspace_id=workspace.id,
            revision=revision,
            sha256=sha256,
            byte_size=len(javascript),
            # mtime=0 keeps the stored bytes a function of the content alone.
            gzip_body=gzip.compress(javascript, compresslevel=9, mtime=0),
            created_by=actor_id,
        )
    )
    session.flush()


def revoke_publication(
    session: Session, *, app_workspace_id: uuid.UUID, actor_id: uuid.UUID
) -> PublicAppPublication | None:
    """Stop serving the app's live publication. ``None`` when nothing was live."""

    publication = live_publication(session, app_workspace_id)
    if publication is None:
        return None
    had_subdomain = bool(publication.subdomain_slug)
    publication.revoked_at = utc_now()
    publication.revoked_by = actor_id
    session.add(publication)
    session.flush()
    if had_subdomain:
        from backend.core.enterprise_hooks import forget_cached_hosts

        forget_cached_hosts()
    return publication


def publication_bundle(
    session: Session, *, publication_id: uuid.UUID, sha256: str
) -> PublicAppBundle | None:
    """A bundle this publication has served, current or earlier."""

    return session.scalar(
        select(PublicAppBundle).where(
            col(PublicAppBundle.publication_id) == publication_id,
            col(PublicAppBundle.sha256) == sha256,
        )
    )


__all__ = [
    "APP_KIND_EXTERNAL",
    "APP_KIND_HOSTED",
    "PublicAppScope",
    "PublicAppUnavailable",
    "PublicationConflict",
    "check_release",
    "live_publication",
    "published_app_id",
    "publication_bundle",
    "publication_embed_origins",
    "publication_link_token",
    "publication_read_limit",
    "rotate_publication_link",
    "publication_presentation",
    "publish_app",
    "resolve_publication",
    "resolve_publication_by_id",
    "revoke_publication",
    "store_read_types",
]
