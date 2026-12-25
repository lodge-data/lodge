"""Public release admission for the content an embed token serves.

An embed serves a publication to anyone holding its token, which is a release
to the public. Publishing only required ``export``, so a publication can hold
content whose ``embed`` rules refuse public release. Every embed therefore
requires ``embed`` on the publication and on its source, evaluated for the
token's anonymous guest reader inside :func:`public_disclosure`, the same way
the interactive public graph evaluates every record it serves.

A snapshot token also serves the publication's frozen payload, so each record
inside it must be releasable too. The payload is a complete, immutable
citation: it is served whole or not at all, never with records silently
removed from under its frozen counts.

- An entity-network snapshot names its entities and relationships. Each must be
  readable by the guest and carry no ``embed`` refusal on the record or any
  field.
- A mapping-network snapshot froze table rows. The publication recorded the
  read and embed requirements of every row and column it copied (see
  :mod:`backend.core.publishing.mapping_export`); the guest must meet each
  one. A mapping snapshot without that evidence cannot be released.
- Document, spreadsheet and transform snapshots hold their workspace's own
  content, which the source check covers.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_gate import (
    OperationRefused,
    require_operation,
)
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    visible_ids,
)
from backend.modules.permissions.disclosure import public_disclosure

_WORKSPACE_SOURCE_TYPES = frozenset({"document_workspace", "spreadsheet", "transform"})


class ReleaseRefused(LookupError):
    """The publication holds content that public release refuses.

    The message never names the record, the requirement or any value.
    """


def assert_embed_release(
    session: Session, publication: PublishedDataset, *, content_mode: str
) -> None:
    """Refuse to serve ``publication`` through an embed of ``content_mode``.

    Runs as the transaction's current principal, which must be the token's
    guest reader. Raises :class:`ReleaseRefused`.
    """
    with _publication_tenant(session, publication), public_disclosure():
        _require_asset_release(session, publication)
        if content_mode == "snapshot":
            _require_snapshot_release(session, publication)


@contextmanager
def _publication_tenant(session: Session, publication: PublishedDataset) -> Iterator[None]:
    """Evaluate a tenantless token (issued before tokens carried one) in the
    publication's own tenant. A token that has a tenant keeps it, so it can
    never be evaluated against another tenant's project."""
    if get_tenant_id() is not None:
        yield
        return
    tenant = session.scalar(
        select(col(Project.tenant_id)).where(col(Project.id) == publication.project_id)
    )
    with tenant_scope(tenant):
        yield


def _require_asset_release(session: Session, publication: PublishedDataset) -> None:
    project_id = publication.project_id
    targets: list[tuple[AssetKind, uuid.UUID]] = [(AssetKind.PUBLISHED_DATASET, publication.id)]
    if publication.source_id is not None:
        targets.extend(
            (kind, publication.source_id) for kind in _source_kinds(publication.source_type)
        )
    try:
        for kind, target_id in targets:
            require_operation(session, project_id, kind, target_id, "embed", properties=None)
    except OperationRefused as exc:
        raise ReleaseRefused("The publication is not released for embedding") from exc


def _source_kinds(source_type: str) -> tuple[AssetKind, ...]:
    """Every kind the publication's source id can name.

    A network source is a workspace or, for older publications, a mapping.
    The guest may not be able to read the source row to tell which, and an id
    names at most one of them, so both are checked.
    """
    if source_type == "network":
        return (AssetKind.NETWORK_WORKSPACE, AssetKind.NETWORK_MAPPING)
    from backend.core.publishing.service import source_kind_for

    kind = source_kind_for(source_type)
    if kind is None:
        raise ReleaseRefused("The publication source type cannot be released")
    return (kind,)


def _require_snapshot_release(session: Session, publication: PublishedDataset) -> None:
    payload = publication.payload if isinstance(publication.payload, dict) else {}
    if publication.source_type in _WORKSPACE_SOURCE_TYPES:
        return
    if publication.source_type != "network":
        raise ReleaseRefused("The publication source type cannot be released")
    source_kind = payload.get("source_kind")
    if source_kind == "entities":
        _require_graph_records(session, publication.project_id, payload)
    elif source_kind == "mapping":
        _require_mapping_evidence(session, publication.project_id, payload)
    elif payload.get("nodes") or payload.get("edges"):
        raise ReleaseRefused("The publication content cannot be released")


def _record_ids(items: Any) -> list[uuid.UUID]:
    if items is None:
        return []
    if not isinstance(items, list):
        raise ReleaseRefused("The publication content cannot be released")
    ids: list[uuid.UUID] = []
    for item in items:
        try:
            ids.append(uuid.UUID(str(item["id"])))
        except (KeyError, TypeError, ValueError) as exc:
            raise ReleaseRefused("The publication content cannot be released") from exc
    return ids


def _require_graph_records(session: Session, project_id: uuid.UUID, payload: dict) -> None:
    for kind, ids in (
        (AssetKind.ENTITY, _record_ids(payload.get("nodes"))),
        (AssetKind.RELATIONSHIP, _record_ids(payload.get("edges"))),
    ):
        unique = set(ids)
        if not unique:
            continue
        if visible_ids(session, project_id, kind, unique) != unique:
            raise ReleaseRefused("The publication content cannot be released")
        if operation_denials(session, project_id, kind, unique, "embed"):
            raise ReleaseRefused("The publication content cannot be released")


def _require_mapping_evidence(session: Session, project_id: uuid.UUID, payload: dict) -> None:
    from backend.core.publishing.mapping_export import RELEASE_EVIDENCE_KEY
    from backend.core.tables.access.resolve import current_scope

    evidence = payload.get(RELEASE_EVIDENCE_KEY)
    if not isinstance(evidence, dict):
        # Published before row requirements were recorded: nothing proves the
        # frozen rows may be released. Publishing the network again records it.
        raise ReleaseRefused("The publication content cannot be released")
    required: set[uuid.UUID] = set()
    for operation in ("read", "embed"):
        values = evidence.get(operation)
        if not isinstance(values, list):
            raise ReleaseRefused("The publication content cannot be released")
        try:
            required.update(uuid.UUID(str(value)) for value in values)
        except ValueError as exc:
            raise ReleaseRefused("The publication content cannot be released") from exc
    if not required:
        return
    scope = current_scope(session, project_id)
    if not all(scope.sees_tuple(value) for value in required):
        raise ReleaseRefused("The publication content cannot be released")


__all__ = ["ReleaseRefused", "assert_embed_release"]
