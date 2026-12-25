"""Checkpointed output amendments with atomic before-images and restoration."""

import uuid
from datetime import datetime

from sqlalchemy import exists, func, text
from sqlmodel import col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.base import utcnow
from backend.models.knowledge.tabular_relationship_bundles import (
    TabularRelationshipBundle as Bundle,
)
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.tabular_output_repair import TabularOutputRepairBackup as Backup
from backend.modules.ontology.projection.materialization_semantics import (
    MAPPING_CONTENT_FINGERPRINT_OPTION,
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.output_repair_plan import REPAIR, require_scope
from backend.modules.ontology.timeseries.cache_completion import (
    CACHE_COMPLETION,
    cache_completion_current,
)

PAGE_SIZE = 500


def _snapshot(bundle):
    return {
        key: [
            v.isoformat() if isinstance(v, datetime) else str(v) if isinstance(v, uuid.UUID) else v
            for v in getattr(bundle, key)
        ]
        for key in (
            "relationship_ids",
            "mapping_ordinals",
            "target_entity_ids",
            "evidence_ids",
            "valid_from_values",
            "valid_to_values",
        )
    }


def _undated(before, ordinals):
    return {
        key: [
            None if ordinal in ordinals else value
            for ordinal, value in zip(before["mapping_ordinals"], before[key], strict=True)
        ]
        for key in ("valid_from_values", "valid_to_values")
    }


def repair_outputs(
    session, *, run, mapping, datatable, phase_checkpoint, progress_callback, terminal_state
):
    if phase_checkpoint is None or terminal_state is None:
        raise ValueError("Output repairs require a leased, cancellable worker.")
    require_scope(mapping, datatable)
    if (run.mapping_id, run.datatable_id, run.project_id, run.tenant_id, run.project_branch_id) != (
        mapping.id,
        datatable.id,
        mapping.project_id,
        mapping.tenant_id,
        mapping.project_branch_id,
    ):
        raise ValueError("Repair run is outside the mapping scope.")
    plan = run.execution_options[REPAIR]
    parent = session.get(TabularOntologyMaterializationRun, uuid.UUID(plan["parent_id"]))
    fields = (
        "tenant_id",
        "project_id",
        "project_branch_id",
        "mapping_id",
        "datatable_id",
        "source_transaction_id",
        "schema_fingerprint",
    )
    if parent is None or any(getattr(run, k) != getattr(parent, k) for k in fields):
        raise ValueError("Repair parent is outside the worker run's scope.")
    root_id = uuid.UUID(plan["root_id"])
    root = session.get(TabularOntologyMaterializationRun, root_id)
    if root is None or any(getattr(root, k) != getattr(run, k) for k in fields):
        raise ValueError("Repair checkpoint is outside the worker run's scope.")
    undo_id = uuid.UUID(plan["undo_root_id"]) if plan.get("undo_root_id") else None
    if undo_id:
        original = session.get(TabularOntologyMaterializationRun, undo_id)
        if original is None or any(getattr(original, k) != getattr(run, k) for k in fields):
            raise ValueError("Restoration checkpoint is outside the worker run scope.")
    if plan.get("kind") == "summaries":
        from backend.modules.ontology.tabular_mapping.summary_repair_worker import repair_summaries

        repair_summaries(
            session,
            run=run,
            mapping=mapping,
            table=datatable,
            phase_checkpoint=phase_checkpoint,
            progress_callback=progress_callback,
        )
        return finish_repair(session, run, mapping, parent, plan, terminal_state)
    scope = (
        Bundle.mapping_id == mapping.id,
        Bundle.project_id == mapping.project_id,
        col(Bundle.tenant_id).is_not_distinct_from(mapping.tenant_id),
        owned_by_clause(Bundle, mapping.project_branch_id),
    )
    done = session.exec(
        select(func.count()).select_from(Backup).where(Backup.run_id == root_id)
    ).one()
    cursor = session.exec(
        select(Backup.bundle_id)
        .where(Backup.run_id == root_id)
        .order_by(col(Backup.bundle_id).desc())
        .limit(1)
    ).first()
    while True:
        phase_checkpoint()
        session.execute(text("SET LOCAL lock_timeout = '5s'"))
        session.execute(text("SET LOCAL statement_timeout = '30s'"))
        session.refresh(mapping, with_for_update=True)
        session.refresh(datatable, with_for_update=True)
        require_scope(mapping, datatable)
        if (
            mapping.mapping_config != plan["before_config"]
            or str(datatable.live_transaction_id) != plan["source_transaction_id"]
        ):
            raise ValueError(
                "Mapping or source changed during repair; committed progress is preserved."
            )
        pending = select(Bundle).where(
            *scope,
            ~exists(
                select(Backup.bundle_id).where(
                    Backup.run_id == root_id, Backup.bundle_id == Bundle.bundle_id
                )
            ),
        )
        if cursor is not None:
            pending = pending.where(Bundle.bundle_id > cursor)
        if undo_id:
            pending = pending.where(
                exists(
                    select(Backup.bundle_id).where(
                        Backup.run_id == undo_id, Backup.bundle_id == Bundle.bundle_id
                    )
                )
            )
        rows = session.exec(
            pending.order_by(Bundle.bundle_id).limit(PAGE_SIZE).with_for_update()
        ).all()
        if not rows:
            break
        originals = {}
        if undo_id:
            originals = {
                b.bundle_id: b.before
                for b in session.exec(
                    select(Backup).where(
                        Backup.run_id == undo_id,
                        col(Backup.bundle_id).in_([b.bundle_id for b in rows]),
                    )
                ).all()
            }
        for bundle in rows:
            before = _snapshot(bundle)
            if undo_id:
                original = originals[bundle.bundle_id]
                expected = {**original, **_undated(original, plan["ordinals"])}
                if before != expected:
                    raise ValueError(
                        "A repaired relationship changed; restoration cannot overwrite it."
                    )
                dates = {k: original[k] for k in ("valid_from_values", "valid_to_values")}
            else:
                dates = _undated(before, plan["ordinals"])
            session.add(Backup(run_id=root_id, bundle_id=bundle.bundle_id, before=before))
            for key, values in dates.items():
                setattr(bundle, key, [datetime.fromisoformat(v) if v else None for v in values])
            bundle.updated_at = utcnow()
            session.add(bundle)
        done += len(rows)
        cursor = rows[-1].bundle_id
        run.rows_processed = done
        session.add(run)
        if progress_callback:
            progress_callback("repairing_relationship_dates", run.rows_processed, run.rows_total)
    if undo_id:
        expected = session.exec(
            select(func.count()).select_from(Backup).where(Backup.run_id == undo_id)
        ).one()
        if done != expected:
            raise ValueError("Some repaired outputs disappeared; restoration is incomplete.")
    elif done != plan["bundles"]:
        raise ValueError("Output coverage changed during repair; refusing to certify completion.")
    remaining = (
        select(Bundle.bundle_id)
        .where(
            *scope,
            ~exists(
                select(Backup.bundle_id).where(
                    Backup.run_id == root_id, Backup.bundle_id == Bundle.bundle_id
                )
            ),
        )
        .limit(1)
    )
    if not undo_id and session.exec(remaining).first() is not None:
        raise ValueError("Outputs changed during repair; new outputs require a fresh preview.")
    return finish_repair(session, run, mapping, parent, plan, terminal_state)


def finish_repair(session, run, mapping, parent, plan, terminal_state):
    # Both repair modes preserve the pinned observation inputs and cache arrays.
    proof_current = cache_completion_current(mapping, parent)
    mapping.mapping_config = plan["after_config"]
    mapping.updated_at = utcnow()
    session.add(mapping)
    # The repaired output is certified against the configuration just written.
    options = {
        **run.execution_options,
        "output_parent_run_id": str(parent.id),
        MAPPING_CONTENT_FINGERPRINT_OPTION: mapping_content_fingerprint(mapping),
    }
    options.pop("force_rebuild", None)
    if proof_current and CACHE_COMPLETION in parent.execution_options:
        options[CACHE_COMPLETION] = {
            **parent.execution_options[CACHE_COMPLETION],
            "mapping_fingerprint": mapping_content_fingerprint(mapping),
            "verified_at": utcnow().isoformat(),
        }
    run.execution_options = options
    for field in ("row_count", "entity_count", "relationship_count"):
        setattr(run, field, getattr(parent, field))
    run.error = None
    session.add(run)
    terminal_state.record("completed")
    return run
