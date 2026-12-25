"""CRUD service for per-project narrative reports.

Thin layer over :class:`~backend.models.documents.reports.Report`. The cross-cutting
concern this module owns is **asset-ref validation**: before any write
commits, every ``AssetRef`` is checked to resolve to an asset row whose
``project_id`` matches the report's project. Cross-project refs are
rejected — a report can't be used as a handle to pull asset rows that
belong to a sibling project, and non-existent ids raise rather than
silently persisting dangling pointers.

Callers own the transaction. ``create``/``update``/``delete`` stage
mutations and flush, leaving commit to the endpoint layer so the outer
tx can bundle domain-event persistence.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.documents.reports import AssetRef, Report, ReportCreate, ReportUpdate
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets import AssetKind, model_for
from backend.modules.project_branches.copy_on_write import (
    branch_kind_scope_clause,
    ensure_working_copy,
    record_branch_deletion,
    visible_row_for_kind,
)

# ``reports`` carries ``project_branch_id`` but is not a registered asset
# kind, so the generic overlay in ``branch_scope_clause`` cannot recognise the
# table and neither can ``visible_scoped_row_or_none``. This module therefore
# names its own branch resource kind and passes it to the kind-explicit
# helpers. The same string is the key merge promotion looks the model up by.
REPORT_RESOURCE_KIND = "report"


class ReportError(Exception):
    """Base for report service errors — callers targeting report
    failures without catching broader exceptions."""


class ReportNotFoundError(ReportError):
    """Raised when a report id does not resolve within the given
    project. Endpoints translate this to 404."""


class ReportVersionConflictError(ReportError):
    """Raised when an update supplies ``if_match_version`` and the
    stored version has advanced. Endpoints translate this to 409."""

    def __init__(self, current_version: int) -> None:
        super().__init__(f"Report has been updated — current version {current_version}")
        self.current_version = current_version


class InvalidAssetRefError(ReportError):
    """Raised when an asset_ref does not resolve to a project-scoped
    asset row. Carries the offending ref for error messages and
    logging. Endpoints translate this to 400.

    The (kind, id) pair is safe to echo — it was supplied by the
    caller, not leaked from the database — so operators can see
    which reference in the payload was rejected.
    """

    def __init__(self, kind: AssetKind, asset_id: uuid.UUID) -> None:
        super().__init__(f"Asset reference not found in project: {kind.value}/{asset_id}")
        self.kind = kind
        self.asset_id = asset_id


def validate_asset_refs(
    session: Session,
    project_id: uuid.UUID,
    refs: list[AssetRef],
) -> None:
    """Raise :class:`InvalidAssetRefError` if any ref fails to resolve
    to an asset row scoped to ``project_id``.

    Batches one query per distinct asset kind rather than one per ref
    — a report with 200 document references issues a single SELECT
    against ``documents`` instead of 200 round-trips.

    Silently accepts an empty list (no references is a valid report
    state — pure narrative with no citations).
    """
    if not refs:
        return

    # Group ids by kind so we can issue one SELECT per kind table.
    by_kind: dict[AssetKind, set[uuid.UUID]] = defaultdict(set)
    for ref in refs:
        by_kind[ref.kind].add(ref.id)

    for kind, ids in by_kind.items():
        model = model_for(kind)
        # Every asset kind exposes ``id`` and ``project_id`` — the
        # registry enforces the project-scoped contract on every
        # entry. If a future kind drops project scoping it must not
        # be referenceable from a report, so we catch that here
        # rather than in the registry.
        if not hasattr(model, "project_id"):
            # No project_id column -> kind is tenant-scoped or
            # global. Reject referencing it from a project-scoped
            # report. Pick any of the ids to surface in the error
            # (they're all equally invalid for this kind).
            raise InvalidAssetRefError(kind, next(iter(ids)))
        stmt = (
            select(col(model.id))
            .where(col(model.id).in_(ids))
            .where(col(model.project_id) == project_id)
        )
        found = set(session.scalars(stmt).all())
        missing = ids - found
        if missing:
            # Pick a deterministic id (sorted) so repeated calls
            # surface the same error, which makes debugging bulk
            # uploads easier.
            raise InvalidAssetRefError(kind, sorted(missing)[0])


def create_report(
    session: Session,
    project_id: uuid.UUID,
    data: ReportCreate,
    *,
    actor_id: Optional[uuid.UUID] = None,
) -> Report:
    """Insert a new report row. Caller owns tx + commit."""
    validate_asset_refs(session, project_id, data.asset_refs)
    report = Report(
        project_id=project_id,
        tenant_id=get_project_tenant_id(session, project_id),
        title=data.title,
        body_markdown=data.body_markdown,
        asset_refs=[ref.model_dump(mode="json") for ref in data.asset_refs],
        version=1,
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(report)
    session.flush()
    return report


def get_report(
    session: Session,
    project_id: uuid.UUID,
    report_id: uuid.UUID,
) -> Report:
    """Return the report row or raise :class:`ReportNotFoundError`.

    Enforces the (project_id, report_id) scoping at the query layer
    — a caller with the project-access gate but a report id from a
    sibling project receives a not-found rather than accidentally
    reading across projects.
    """
    report = _visible_report(session, project_id, report_id)
    if report is None:
        raise ReportNotFoundError("Report not found")
    return report


def _visible_report(
    session: Session,
    project_id: uuid.UUID,
    report_id: uuid.UUID,
) -> Optional[Report]:
    """Resolve a caller-supplied report id, then re-check the project.

    The project check stays here rather than moving into the shared resolver:
    a caller holding the project-access gate but a report id from a sibling
    project must get a not-found, and that has to hold for a branch working
    copy too.
    """

    report = visible_row_for_kind(
        session,
        Report,
        report_id,
        resource_kind=REPORT_RESOURCE_KIND,
    )
    if report is None or report.project_id != project_id:
        return None
    return report


def list_reports(
    session: Session,
    project_id: uuid.UUID,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[Report]:
    """Return reports for the project, newest-updated first."""
    stmt = (
        select(Report)
        .where(col(Report.project_id) == project_id)
        .where(branch_kind_scope_clause(Report, resource_kind=REPORT_RESOURCE_KIND))
        .order_by(col(Report.updated_at).desc(), col(Report.id).desc())
        .limit(limit)
        .offset(offset)
    )
    return list(session.scalars(stmt).all())


def update_report(
    session: Session,
    project_id: uuid.UUID,
    report_id: uuid.UUID,
    data: ReportUpdate,
    *,
    actor_id: Optional[uuid.UUID] = None,
) -> Report:
    """Apply partial update. Raises :class:`ReportVersionConflictError`
    if ``if_match_version`` was supplied and the row has advanced.
    Caller owns tx + commit.
    """
    visible = _visible_report(session, project_id, report_id)
    if visible is None:
        raise ReportNotFoundError("Report not found")
    # SELECT FOR UPDATE so two concurrent writers serialize through
    # the row lock rather than racing on the version check. Locking the
    # resolved row (Main's, on a branch's first edit) also serializes two
    # branch writers forking the same report.
    report = session.scalars(
        select(Report).where(col(Report.id) == visible.id).with_for_update()
    ).one()
    # Editing a report still inherited from Main is rejected at flush while a
    # branch is checked out, so fork it here; on Main this returns the row
    # unchanged and the whole path behaves exactly as before.
    report = ensure_working_copy(
        session,
        report,
        resource_kind=REPORT_RESOURCE_KIND,
        display_name=report.title,
        actor_id=actor_id,
    )

    if data.if_match_version is not None and data.if_match_version != report.version:
        raise ReportVersionConflictError(report.version)

    if data.asset_refs is not None:
        validate_asset_refs(session, project_id, data.asset_refs)
        report.asset_refs = [ref.model_dump(mode="json") for ref in data.asset_refs]
    if data.title is not None:
        report.title = data.title
    if data.body_markdown is not None:
        report.body_markdown = data.body_markdown

    report.version += 1
    report.updated_by = actor_id
    session.add(report)
    session.flush()
    return report


def delete_report(
    session: Session,
    project_id: uuid.UUID,
    report_id: uuid.UUID,
) -> None:
    """Hard-delete the report. Raises :class:`ReportNotFoundError`
    when no row matches — idempotent behavior belongs at the
    endpoint layer (a 204 on missing row), not here."""
    report = get_report(session, project_id, report_id)
    # Inside a branch this tombstones the report for the branch instead of
    # destroying Main's row; merge carries the removal to Main. On Main it is
    # the same hard delete it always was.
    record_branch_deletion(
        session,
        report,
        resource_kind=REPORT_RESOURCE_KIND,
        display_name=report.title,
    )
    session.flush()


__all__ = [
    "InvalidAssetRefError",
    "ReportError",
    "ReportNotFoundError",
    "ReportVersionConflictError",
    "create_report",
    "delete_report",
    "get_report",
    "list_reports",
    "update_report",
    "validate_asset_refs",
]
