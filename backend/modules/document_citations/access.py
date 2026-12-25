"""Who may have a citation checked, and which documents a check may read.

Quote verification reveals whether text occurs in a document and where, so a
check made on someone's behalf takes the same gates as reading the content:
the ``asset.read.content`` capability, export-control clearance, and a
document that is in the project, not deleted, and not consent-revoked.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlmodel import Session, col, select

from backend.core.auth.viewer_principal import reads_through_app
from backend.models.documents.documents import Document

CONTENT_CAPABILITY = "asset.read.content"


def principal_can_read_content(
    session: Session,
    *,
    project_id: uuid.UUID,
    principal: Any,
    capabilities: frozenset[str] | None = None,
) -> bool:
    """Whether ``principal`` (an ``AuthUser``, a user id, or None) may read
    document content in the project. ``capabilities``, when the caller has
    already resolved them, stand in for the capability lookup; export controls
    are always checked."""

    from backend.core.auth.base import AuthUser
    from backend.core.authz.resolver import has_capability
    from backend.core.policies.project_policy import (
        ProjectPolicyError,
        ProjectPolicyOperation,
        enforce_project_policy,
    )
    from backend.models.access.users import User

    if principal is None:
        return False
    if isinstance(principal, AuthUser):
        actor: Any = principal
        actor_id = None
        is_admin = principal.is_admin
    else:
        actor = None
        actor_id = principal if isinstance(principal, uuid.UUID) else uuid.UUID(str(principal))
        user = session.get(User, actor_id)
        if user is None or not user.is_active:
            return False
        is_admin = bool(user.is_admin)
    if capabilities is not None:
        allowed = CONTENT_CAPABILITY in capabilities
    else:
        allowed = has_capability(
            session, project_id, actor or actor_id, CONTENT_CAPABILITY, is_admin=is_admin
        )
    if not allowed:
        return False
    try:
        enforce_project_policy(
            session,
            project_id=project_id,
            operation=ProjectPolicyOperation.EXPORT_CONTROLS_CHECK,
            actor=actor,
            actor_id=actor_id,
        )
    except ProjectPolicyError:
        return False
    return True


def citable_document(
    session: Session,
    document_id: uuid.UUID,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> Document | None:
    """The document when a citation may be checked against it: in the project
    (and tenant), not deleted, and with no revoked consent. Otherwise None,
    which callers report exactly like a document that does not exist."""

    from backend.modules.compliance.consent import has_any_revoked_consent

    document = session.get(Document, document_id)
    if (
        document is None
        or document.project_id != project_id
        or (document.tenant_id is not None and document.tenant_id != tenant_id)
        or document.deleted_at is not None
        or has_any_revoked_consent(session, document_id)
    ):
        return None
    return document


def readable_quote_documents(
    session: Session,
    document_ids: Iterable[uuid.UUID],
    *,
    tenant_id: uuid.UUID | None,
    principal: Any,
) -> dict[uuid.UUID, Document]:
    """The documents among ``document_ids`` whose cited quotes ``principal`` may read.

    A cited quote is document text, and so is the document's title as the
    citations read names only documents its reader may open: both are shown
    only with the content access a page read takes, in the document's own
    project, and through an API key only one granted ``read:documents`` there.
    A document deleted, consent-revoked or outside the tenant is never
    readable. A reader of a published app reads only the documents the app
    releases as evidence. For a member, three queries at most whatever the
    number of documents, the capability check memoized per project.
    """

    from backend.modules.compliance.consent import revoked_document_ids

    wanted = list(dict.fromkeys(document_ids))
    if not wanted or principal is None:
        return {}
    if reads_through_app(principal):
        # The release already requires a live, unrevoked document of the app's tenant.
        wanted = list(released_to_app_viewer(session, principal, wanted))
        if not wanted:
            return {}
    documents = session.exec(
        select(Document).where(
            col(Document.id).in_(wanted),
            col(Document.deleted_at).is_(None),
            col(Document.project_id).is_not(None),
            col(Document.tenant_id).is_not_distinct_from(tenant_id),
        )
    ).all()
    if reads_through_app(principal):
        return {document.id: document for document in documents}
    revoked = revoked_document_ids(session, [document.id for document in documents])
    readable_projects: dict[uuid.UUID, bool] = {}
    readable: dict[uuid.UUID, Document] = {}
    for document in documents:
        if document.id in revoked or document.project_id is None:
            continue
        if document.project_id not in readable_projects:
            readable_projects[document.project_id] = may_read_document_content(
                session, document.project_id, document.tenant_id, principal
            )
        if readable_projects[document.project_id]:
            readable[document.id] = document
    return readable


def released_to_app_viewer(
    session: Session, principal: Any, document_ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """The documents among ``document_ids`` that the published app ``principal``
    reads releases (``public_apps.evidence_documents``). Empty for anyone who is
    not reading through a published app."""

    from backend.modules.public_apps.evidence_documents import released_evidence_documents

    return released_evidence_documents(session, principal, document_ids)


def may_read_document_content(
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    principal: Any,
) -> bool:
    """Content access in the document's project, for the principal and for the
    API key the request came through, if any."""

    from backend.core.auth.api_key_origin import current_api_key_origin
    from backend.modules.api_keys.merge_grant import keys_without_scope

    if keys_without_scope(
        session,
        current_api_key_origin(),
        "read:documents",
        project_id=project_id,
        tenant_id=tenant_id,
    ):
        return False
    return principal_can_read_content(session, project_id=project_id, principal=principal)


__all__ = [
    "CONTENT_CAPABILITY",
    "citable_document",
    "principal_can_read_content",
    "may_read_document_content",
    "readable_quote_documents",
    "released_to_app_viewer",
]
