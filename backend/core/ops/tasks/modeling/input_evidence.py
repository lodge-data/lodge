"""Compute model input evidence after an input table changes, before anyone opens the model.

Listing a model's history verifies every run against its inputs' current heads.
Each input table write moves that head, so this task derives the new evidence
in the background, as each run's requester, and stores it for the readers.
"""

from __future__ import annotations

import logging
import time
import uuid

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.modeling.lifecycle import ModelRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.actor_access import actor_reader
from backend.modules.modeling.input_evidence import record_warm_attempt, stale_model_runs

logger = logging.getLogger(__name__)

#: Candidate runs fetched per tick, newest first.
WARM_CANDIDATES = 200
#: Scan time one tick may spend. A cold run costs a few seconds per input;
#: runs that share an input snapshot reuse the first one's stored evidence.
WARM_BUDGET_SECONDS = 90.0


def run_scheduled_model_input_evidence(session: Session) -> None:
    stale = stale_model_runs(session, WARM_CANDIDATES)
    session.commit()
    deadline = time.monotonic() + WARM_BUDGET_SECONDS
    for item in stale:
        if time.monotonic() >= deadline:
            break
        run_id = uuid.UUID(item["run"])
        project = session.get(Project, uuid.UUID(item["project"]))
        if project is None:
            continue
        branch = uuid.UUID(item["branch"]) if item.get("branch") else None
        with (
            actor_reader(session, project, uuid.UUID(item["actor"]), fresh=True) as reader,
            selected_branch_scope(branch),
        ):
            _warm(reader, run_id)
            record_warm_attempt(reader, run_id)
            reader.commit()


def _warm(reader: Session, run_id: uuid.UUID) -> None:
    from backend.modules.modeling.snapshot_access import require_run

    run = reader.get(ModelRun, run_id)
    if run is None:
        return
    try:
        # The run's own receipt supplies its migration review, as for a reader.
        # Evidence is stored as it is derived, before the requester's own checks,
        # so a refusal for this person still leaves it for every other reader.
        require_run(reader, run, record=False)
    except (HTTPException, PermissionError) as exc:
        reason = exc.detail if isinstance(exc, HTTPException) else exc
        logger.info(
            "Model run %s input evidence not admitted for its requester: %s", run_id, reason
        )
        reader.rollback()
    except Exception:
        # One unreadable run must not stall every other model's warm-up. The
        # attempt is still recorded, so it retries only after its inputs change.
        logger.exception("Model run %s input evidence warm-up failed", run_id)
        reader.rollback()


__all__ = ["run_scheduled_model_input_evidence"]
