"""Shared source data for agency-specific DMP renderers.

One :class:`DmpContext` snapshot feeds every agency-specific renderer
(NSF DMP, NIH DMSP, …). The gather step runs on a live DB session; the
renderers are pure functions of the context, so they test with
hand-built fixtures and never require a DB.

Split from the NSF-specific module when the NIH DMSP landed and
confirmed the per-agency fields are presentation only — the
underlying sources (project name, asset counts, IRB, publications)
are identical. Keeping one gatherer avoids drift between agencies
and means a future per-agency field (e.g. NIH ClinicalTrials.gov
registration) extends the single dataclass.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from pydantic import ValidationError
from sqlmodel import Session, col, func, select

from backend.models.access.users import User
from backend.models.projects.projects import IrbMetadata, Project
from backend.models.publishing import PublishedDataset
from backend.modules.assets import gallery_visible_kinds, model_for

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DmpPublication:
    """One published-dataset row flattened for the DMP renderers."""

    label: str
    description: Optional[str]
    doi: Optional[str]
    license: Optional[str]
    publisher: Optional[str]
    publication_year: Optional[int]


@dataclass(frozen=True)
class DmpContext:
    """Frozen snapshot of project state the DMP renderers consume."""

    project_name: str
    project_description: Optional[str]
    project_owner_name: Optional[str]
    generated_on: date
    asset_counts: dict[str, int] = field(default_factory=dict)
    irb: Optional[IrbMetadata] = None
    publications: tuple[DmpPublication, ...] = ()


def gather_dmp_context(session: Session, project_id: uuid.UUID) -> DmpContext:
    """Read project + assets + publications + IRB for a DMP render.

    Raises :class:`LookupError` when the project is missing — the
    endpoint layer translates to 404.

    Behavior quirks preserved for both agencies:

    - **Owner line uses ``display_name`` only.** Never falls back to
      email. DMPs travel outside the platform (attached to grant
      submissions, forwarded to program officers); leaking the PI's
      email has a wider blast radius than operators typically want.
      A blank ``display_name`` yields ``project_owner_name=None`` and
      the renderer omits the PI line entirely.
    - **IRB validation failure degrades to absent.** A stale or
      hand-edited JSONB row that fails ``IrbMetadata.model_validate``
      MUST NOT 500 the export — the renderer surfaces the standard
      "describe whether the project involves human subjects"
      placeholder instead, which is equivalent to an operator who
      never configured IRB in the first place.
    - **Archived assets + publications excluded.** DMPs describe the
      live project deliverables; soft-archived rows would mislead a
      program officer about what the project will actually produce.
    """
    project = session.get(Project, project_id)
    if project is None:
        raise LookupError(f"Project {project_id} not found")

    owner_name: Optional[str] = None
    if project.owner_id is not None:
        owner = session.get(User, project.owner_id)
        if owner is not None:
            display = (getattr(owner, "display_name", None) or "").strip()
            owner_name = display or None

    asset_counts: dict[str, int] = {}
    for info in gallery_visible_kinds():
        if not info.is_project_scoped:
            continue
        model = model_for(info.kind)
        if not hasattr(model, "project_id"):
            continue
        stmt = select(func.count()).select_from(model).where(col(model.project_id) == project_id)
        if hasattr(model, "archived_at"):
            stmt = stmt.where(col(model.archived_at).is_(None))
        count = session.execute(stmt).scalar_one()
        if count:
            asset_counts[info.display_plural] = int(count)

    irb: Optional[IrbMetadata] = None
    if project.irb_metadata is not None:
        try:
            irb = IrbMetadata.model_validate(project.irb_metadata)
        except ValidationError:
            logger.warning(
                "Project %s irb_metadata failed validation; treating as absent for DMP rendering.",
                project_id,
            )

    pub_stmt = (
        select(PublishedDataset)
        .where(col(PublishedDataset.project_id) == project_id)
        .where(col(PublishedDataset.archived_at).is_(None))
        .order_by(col(PublishedDataset.created_at).asc())
    )
    publications: list[DmpPublication] = []
    for row in session.scalars(pub_stmt).all():
        meta = row.citation_metadata or {}
        publications.append(
            DmpPublication(
                label=row.label,
                description=row.description,
                doi=_str_or_none(meta.get("doi")),
                license=_str_or_none(meta.get("license")),
                publisher=_str_or_none(meta.get("publisher")),
                publication_year=_int_or_none(meta.get("publication_year")),
            )
        )

    return DmpContext(
        project_name=project.name,
        project_description=project.description,
        project_owner_name=owner_name,
        generated_on=date.today(),
        asset_counts=asset_counts,
        irb=irb,
        publications=tuple(publications),
    )


def _str_or_none(value: object) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _int_or_none(value: object) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# Sentinel the per-agency renderers inject wherever the PI must edit
# before submission. Scan target is literally the string "[TODO:"
# so a final review pass is a single search across the rendered doc.
TODO_MARK = "[TODO: "


def single_line(value: Optional[str]) -> Optional[str]:
    """Flatten a free-form IRB/text field to a single line.

    Interior ``\\n`` / ``\\r`` characters corrupt markdown rendering
    when the value is embedded in a prose sentence (the reader sees
    a broken paragraph; the PDF renderer treats the sequence as a
    hard break). IrbMetadata fields are validated for strip-empty
    but not for interior newlines, and a paste from an external
    system could easily carry them.

    Returns ``None`` for ``None``, otherwise replaces any CR/LF
    run with a single space and collapses multiple spaces.
    """
    if value is None:
        return None
    flattened = " ".join(value.split())
    return flattened or None


__all__ = [
    "DmpContext",
    "DmpPublication",
    "TODO_MARK",
    "gather_dmp_context",
    "single_line",
]
