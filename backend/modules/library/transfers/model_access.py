"""Retain original model source floors in complete archives and download checks."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.modules.modeling.snapshot_access import require_run, require_version


def require_snapshot(session: Session, kind: str, identity: uuid.UUID) -> dict:
    model, guard = (ModelRun, require_run) if kind == "run" else (ModelVersion, require_version)
    if kind not in ("run", "version"):
        raise HTTPException(409, "The saved model content is unavailable")
    row = visible_scoped_row_or_none(session, model, identity)
    if row is None:
        raise HTTPException(404, "The saved model content is unavailable")
    return guard(session, row, operation="export")


def retain_snapshot(
    session: Session, kind: str, identity: uuid.UUID, snapshots: list[dict]
) -> None:
    require_snapshot(session, kind, identity)
    reference = {"kind": kind, "id": str(identity)}
    if reference not in snapshots:
        snapshots.append(reference)


def finish_snapshots(session: Session, snapshots: list[dict]) -> set[uuid.UUID]:
    captured: set[uuid.UUID] = set()
    for ref in snapshots:
        proof = require_snapshot(session, ref["kind"], uuid.UUID(ref["id"]))
        captured.update(uuid.UUID(value) for value in proof["read_tuples"] + proof["export_tuples"])
    return captured
