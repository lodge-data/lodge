"""The documents a published app releases to its viewers as evidence.

A viewer of a published app reads records with no content access, so a value's
cited passage and the page it is on stay hidden. The app's publisher may name
documents to release. A release is decided again on every read: the document
must be in the app's project or a source project the app reads right now, not
deleted, with no revoked consent, in a project that may be released publicly,
and the publisher who released it must still read its content (the
``asset.read.content`` capability and export controls). The publisher's own
content access is what a release passes on, so it can never reach further than
the publisher could read.

The routes check the publisher; this module holds the rules.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document
from backend.models.workspaces.app_publication_evidence import PublicationEvidenceDocument
from backend.modules.assets.types import AssetKind
from backend.modules.compliance.consent import revoked_document_ids
from backend.modules.document_citations.access import principal_can_read_content
from backend.modules.permissions.data_access.record_admission import hidden_ids
from backend.modules.public_apps.sources import SourceOwner, may_be_released

#: More documents than any app cites; a longer list is refused.
MAX_EVIDENCE_DOCUMENTS = 500


class EvidenceDocumentRefused(ValueError):
    """A release that cannot stand. The message is safe to show the caller."""


def app_evidence_documents(
    session: Session, owner: SourceOwner
) -> list[PublicationEvidenceDocument]:
    """Every document the app has released, oldest first."""

    return list(
        session.scalars(
            select(PublicationEvidenceDocument)
            .where(_owned_by(owner.id))
            .order_by(
                col(PublicationEvidenceDocument.created_at), col(PublicationEvidenceDocument.id)
            )
        )
    )


def declare_evidence_documents(
    session: Session,
    *,
    owner: SourceOwner,
    requested: Sequence[uuid.UUID],
    actor_id: uuid.UUID,
    app_projects: Iterable[uuid.UUID],
    can_read_content: Callable[[uuid.UUID], bool],
) -> tuple[list[PublicationEvidenceDocument], list[PublicationEvidenceDocument]]:
    """Make the app's released documents exactly ``requested``; return (added, removed).

    Every listed document, new or already released, must be one the publisher
    (``can_read_content``, per project) reads, in one of ``app_projects`` (the
    app's own project and the sources it reads now), not deleted, with no revoked
    consent, in a project that may be released publicly, and not marked as kept
    out of published apps (its ``embed`` requirement). A document already
    released is now backed by this publisher. A document left out is removed. A
    document the caller cannot read and one that does not exist are refused with
    the same message.
    """

    wanted = list(dict.fromkeys(requested))
    if len(wanted) > MAX_EVIDENCE_DOCUMENTS:
        raise EvidenceDocumentRefused(
            f"An app can release at most {MAX_EVIDENCE_DOCUMENTS} evidence documents."
        )
    projects = set(app_projects)
    documents = {
        document.id: document
        for document in session.scalars(
            select(Document).where(
                col(Document.id).in_(wanted),
                col(Document.deleted_at).is_(None),
                col(Document.tenant_id).is_not_distinct_from(owner.tenant_id),
            )
        )
    }
    revoked = revoked_document_ids(session, list(documents))
    allowed: dict[uuid.UUID, bool] = {}
    for document_id in wanted:
        document = documents.get(document_id)
        project_id = document.project_id if document is not None else None
        if project_id is not None and project_id not in allowed:
            allowed[project_id] = project_id in projects and can_read_content(project_id)
        if project_id is None or document_id in revoked or not allowed[project_id]:
            raise EvidenceDocumentRefused(
                "An evidence document must be a document you can read in this app's project "
                "or in a source project it reads."
            )
    for project_id in allowed:
        if not may_be_released(session, project_id):
            raise EvidenceDocumentRefused("This project's data may not be released publicly.")
    if _withheld_from_apps(session, [(d, documents[d].project_id) for d in wanted]):
        raise EvidenceDocumentRefused(
            "A document marked as not shown in published apps cannot be released."
        )
    existing = {row.document_id: row for row in app_evidence_documents(session, owner)}
    removed = [row for document_id, row in existing.items() if document_id not in wanted]
    for row in removed:
        session.delete(row)
    added: list[PublicationEvidenceDocument] = []
    for document_id in wanted:
        current = existing.get(document_id)
        if current is None:
            row = PublicationEvidenceDocument(
                tenant_id=owner.tenant_id,
                publication_id=owner.publication_id,
                external_app_id=owner.external_app_id,
                document_id=document_id,
                added_by=actor_id,
            )
            added.append(row)
        elif current.added_by == actor_id:
            continue
        else:
            row = current
            row.added_by = actor_id
        session.add(row)
    session.flush()
    return added, removed


def released_evidence_documents(
    session: Session, principal: Any, document_ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """The documents among ``document_ids`` the app ``principal`` reads through releases.

    ``principal`` is a viewer of a published app (its ``viewer_publication_id``
    names the app); anyone else gets nothing. The document rows are read as the
    viewer, so row-level security still withholds any document the viewer may
    not see at all. One query for the releases and their documents, one for
    consent, and the publisher check once per publisher and project.
    """

    app_id = getattr(principal, "viewer_publication_id", None)
    app_projects = list(getattr(principal, "granted_project_ids", None) or ())
    wanted = list(dict.fromkeys(document_ids))
    if app_id is None or not app_projects or not wanted:
        return set()
    rows = session.execute(
        select(
            col(PublicationEvidenceDocument.document_id),
            col(PublicationEvidenceDocument.added_by),
            col(Document.project_id),
        )
        .join(Document, col(Document.id) == col(PublicationEvidenceDocument.document_id))
        .where(
            _owned_by(app_id),
            col(PublicationEvidenceDocument.document_id).in_(wanted),
            col(Document.deleted_at).is_(None),
            col(Document.project_id).in_(app_projects),
            col(Document.tenant_id).is_not_distinct_from(getattr(principal, "tenant_id", None)),
        )
    ).all()
    revoked = revoked_document_ids(session, [row[0] for row in rows])
    decided: dict[tuple[uuid.UUID, uuid.UUID], bool] = {}
    released: set[uuid.UUID] = set()
    for document_id, added_by, project_id in rows:
        if added_by is None or document_id in revoked:
            continue
        key = (project_id, added_by)
        if key not in decided:
            decided[key] = may_be_released(session, project_id) and principal_can_read_content(
                session, project_id=project_id, principal=added_by
            )
        if decided[key]:
            released.add(document_id)
    # A document marked later as not shown in published apps stops reaching them.
    return released - _withheld_from_apps(
        session, [(row[0], row[2]) for row in rows if row[0] in released]
    )


def _withheld_from_apps(
    session: Session, documents: Iterable[tuple[uuid.UUID, uuid.UUID | None]]
) -> set[uuid.UUID]:
    """The documents among ``(document_id, project_id)`` whose ``embed`` requirement
    keeps them out of published apps."""

    by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
    for document_id, project_id in documents:
        if project_id is not None:
            by_project.setdefault(project_id, []).append(document_id)
    withheld: set[uuid.UUID] = set()
    for project_id, ids in by_project.items():
        withheld |= hidden_ids(session, project_id, AssetKind.DOCUMENT, ids, "embed")
    return withheld


def _owned_by(app_id: uuid.UUID) -> Any:
    return or_(
        col(PublicationEvidenceDocument.publication_id) == app_id,
        col(PublicationEvidenceDocument.external_app_id) == app_id,
    )


__all__ = [
    "MAX_EVIDENCE_DOCUMENTS",
    "EvidenceDocumentRefused",
    "app_evidence_documents",
    "declare_evidence_documents",
    "released_evidence_documents",
]
