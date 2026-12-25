"""Label and failure-sample helpers for projection-run reads."""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any

from sqlmodel import Session, col, select

from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind


def source_labels(
    session: Session,
    rows: list[OntologyProjectionRun],
) -> dict[tuple[str, uuid.UUID], str]:
    grouped: dict[str, set[uuid.UUID]] = defaultdict(set)
    for row in rows:
        grouped[row.source_asset_kind].add(row.source_asset_id)
    return labels_for_refs(
        session, {(kind, asset_id) for kind, ids in grouped.items() for asset_id in ids}
    )


def labels_for_refs(
    session: Session,
    refs: set[tuple[str, uuid.UUID]],
) -> dict[tuple[str, uuid.UUID], str]:
    grouped: dict[str, set[uuid.UUID]] = defaultdict(set)
    for kind, asset_id in refs:
        grouped[kind].add(asset_id)
    labels: dict[tuple[str, uuid.UUID], str] = {}
    add_labels(
        session,
        labels,
        AssetKind.DATATABLE.value,
        grouped.get(AssetKind.DATATABLE.value, set()),
        DataTable,
        "display_name",
    )
    add_labels(
        session,
        labels,
        AssetKind.DOCUMENT.value,
        grouped.get(AssetKind.DOCUMENT.value, set()),
        Document,
        "title",
    )
    add_labels(
        session,
        labels,
        AssetKind.ENTITY.value,
        grouped.get(AssetKind.ENTITY.value, set()),
        Entity,
        "canonical_name",
    )
    add_labels(
        session,
        labels,
        AssetKind.TABULAR_ONTOLOGY_MAPPING.value,
        grouped.get(AssetKind.TABULAR_ONTOLOGY_MAPPING.value, set()),
        TabularOntologyMapping,
        "name",
    )
    add_labels(
        session,
        labels,
        AssetKind.TRANSFORM.value,
        grouped.get(AssetKind.TRANSFORM.value, set()),
        Transform,
        "display_name",
    )
    return labels


def add_labels(
    session: Session,
    labels: dict[tuple[str, uuid.UUID], str],
    kind: str,
    ids: set[uuid.UUID],
    model: Any,
    name_attr: str,
) -> None:
    if not ids:
        return
    rows = session.scalars(select(model).where(col(model.id).in_(ids))).all()
    for row in rows:
        labels[(kind, row.id)] = str(getattr(row, name_attr) or f"{kind} {str(row.id)[:8]}")


def failure_samples_by_run(
    session: Session,
    rows: list[OntologyProjectionRun],
) -> dict[uuid.UUID, list[str]]:
    materialization_to_runs: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for row in rows:
        raw = (row.metadata_json or {}).get("tabular_materialization_run_id")
        if not raw:
            continue
        try:
            materialization_to_runs[uuid.UUID(str(raw))].append(row.id)
        except ValueError:
            continue
    if not materialization_to_runs:
        return {}
    stmt = select(TabularOntologyMaterializationRun).where(
        col(TabularOntologyMaterializationRun.id).in_(set(materialization_to_runs))
    )
    samples: dict[uuid.UUID, list[str]] = defaultdict(list)
    for materialization in session.scalars(stmt).all():
        run_ids = materialization_to_runs.get(materialization.id)
        if not run_ids:
            continue
        for item in (materialization.failures or [])[:3]:
            sample = failure_sample_text(item)
            for run_id in run_ids:
                samples[run_id].append(sample)
    return dict(samples)


def failure_sample_text(item: Any) -> str:
    if isinstance(item, dict):
        for key in ("error", "message", "detail"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:500]
        return str(item)[:500]
    return str(item)[:500]
