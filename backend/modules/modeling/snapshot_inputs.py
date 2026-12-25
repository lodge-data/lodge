"""Capture authenticated complete input evidence on the run actor's RLS connection."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.tables.access.destination_rows import selection_head
from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor
from backend.core.tables.access.row_provenance import InvalidRowProvenance
from backend.core.tables.access.schema_markings import canonical_schema_markings
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.actor_access import actor_reader
from backend.modules.modeling.errors import ModelAdmissionError, ModelInputsRestricted
from backend.modules.modeling.input_evidence import (
    InputEvidence,
    InputEvidenceKey,
    load_input_evidence,
    store_input_evidence,
)
from backend.modules.modeling.input_scan import scan_input_binding
from backend.modules.modeling.read_fence import fenced, table_head_key
from backend.modules.modeling.retained_inputs import retained_transaction
from backend.modules.modeling.run_inputs import resolve_transaction
from backend.modules.modeling.snapshot_access import capture_run, require_run, require_version

logger = logging.getLogger(__name__)


class _InputsHidden(CompleteCopyRefused):
    """This reader may not see every original row and column."""


def _table_evidence(
    session: Session,
    run: ModelRun,
    user: AuthUser,
    checkpoint: Callable[[], None],
    *,
    retained: bool = False,
    migration_review: bool = False,
    unrestricted_history: bool | None = None,
    checked_tables: set[str] | None = None,
) -> tuple[set[str], set[str], set[str]]:
    """``checked_tables`` collects each table whose current schema was checked."""

    reads: set[str] = set()
    exports: set[str] = set()
    markings: set[str] = set()
    historical_floor: list[uuid.UUID] | None = None
    if migration_review:
        if unrestricted_history is None:
            historical_floor = session.scalar(
                text("SELECT lodge_model_history_review_floor(:run)"), {"run": run.id}
            )
        elif unrestricted_history and session.scalar(
            text("SELECT lodge_project_unrestricted_access(:project)"),
            {"project": run.project_id},
        ):
            historical_floor = list(
                session.execute(
                    text(
                        "SELECT tuple_id FROM principal_visible_tuples WHERE project_id=:project "
                        "AND principal_kind='user' AND principal_id=:actor"
                    ),
                    {"project": run.project_id, "actor": user.user_id},
                ).scalars()
            )
    for binding in run.input_bindings:
        if binding.get("kind") == "video":
            continue
        if binding.get("kind", "datatable") != "datatable":
            raise _identity_unavailable()
        if retained:
            table, transaction, current = retained_transaction(session, run, binding)
        else:
            table, transaction = resolve_transaction(
                session,
                project_id=run.project_id,
                project_branch_id=run.project_branch_id,
                table_id=uuid.UUID(binding["table_id"]),
                transaction_id=uuid.UUID(binding["transaction_id"]),
                allow_inherited=True,
            )
            current = table
        if retained:
            _pin_current(session, current)
        consumed_names = {
            str(column["name"])
            for column in transaction.schema_snapshot
            if not is_internal_column(str(column["name"]))
        }
        current_columns = [
            column for column in current.columns if str(column["name"]) in consumed_names
        ]
        if {
            str(column["name"]) for column in current_columns
        } != consumed_names and historical_floor is None:
            raise _identity_unavailable()
        schemas = canonical_schema_markings(
            session, [(table, transaction.schema_snapshot), (current, current_columns)]
        )
        if any(keys is None for schema in schemas for keys in schema.values()):
            raise CompleteCopyRefused("The model's historical input classification is unresolved")
        if checked_tables is not None:
            # After a merge the run still names its branch copy, while its sealed
            # evidence names the Main table that copy became.
            checked_tables.update((str(table.id), str(current.id)))
        markings.update(
            key
            for schema in schemas
            for keys in schema.values()
            if keys is not None
            for key in keys
        )
        if retained and historical_floor is not None:
            # The reviewed immutable receipt already authenticated these bytes.
            # Recheck live clearance after fencing current metadata; opening a
            # model must not rescan its historical training files.
            floor = session.scalar(
                text("SELECT lodge_model_history_review_floor(:run)"), {"run": run.id}
            )
            if floor is None:
                raise CompleteCopyRefused("The model's complete historical inputs are unavailable")
            reads.update(map(str, floor))
            exports.update(map(str, floor))
            continue
        if table.id == current.id and table.live_transaction_id == transaction.id:
            # The signed receipt already covers every authenticated row at this
            # immutable head. Live metadata rules are checked by the SQL receiver.
            if retained:
                continue
            with open_governed_table_selection(
                session, table, user, operation="read", complete=True
            ) as selection:
                for batch in selection:
                    checkpoint()
                    reads.update(str(value) for value in batch.tuple_ids)
                    exports.update(
                        str(value) for value in batch.operation_tuple_ids.get("export", ())
                    )
            continue
        governor = ReadGovernor.for_snapshot(session, table, transaction.id)
        names = [
            str(column["name"])
            for column in transaction.schema_snapshot
            if not is_internal_column(str(column["name"]))
        ]
        if governor.visible_columns(names) != names and historical_floor is None:
            raise _InputsHidden("The model's complete historical input columns are unavailable")
        head = _current_model_input_head(
            session,
            table,
            [str(column["name"]) for column in current_columns]
            if historical_floor is not None
            else names,
        )
        matchable = historical_floor is None and set(names) <= {
            str(column["name"]) for column in current.columns
        }
        current_head = _current_model_input_head(session, current, names) if matchable else None
        evidence, key = None, None
        if current_head is not None and _rows_never_restricted(session, table, current):
            evidence = InputEvidence.open_rows()
        elif retained:
            key = InputEvidenceKey.build(
                table=table,
                transaction_id=transaction.id,
                current=current,
                names=names,
                source_head=head,
                current_head=current_head,
                migration_review=migration_review,
            )
            evidence = _load_evidence(session, key)
        if evidence is None:
            evidence = scan_input_binding(
                session,
                table=table,
                transaction_id=transaction.id,
                current=current,
                names=names,
                governor=governor,
                source_head=head,
                current_head=current_head,
                migration_review=migration_review,
                checkpoint=checkpoint,
            )
            if key is not None:
                _store_evidence(key, evidence)
        if any(not governor.scope.sees_tuple(value) for value in evidence.original_reads):
            raise _InputsHidden("The model's complete historical input rows are unavailable")
        reads.update(evidence.original_reads)
        exports.update(evidence.original_exports)
        if historical_floor is not None:
            # The preserved migration baseline proves this project had
            # no original row scopes or markings. Admit its exact saved
            # bytes only when the person holds every current project
            # tuple, and retain those requirements on the model.
            reads.update(map(str, historical_floor))
            exports.update(map(str, historical_floor))
            continue
        if current_head is None or not evidence.matched:
            raise _identity_unavailable()
        reads.update(evidence.matched_reads, current_head["operation_floors"]["read"])
        exports.update(evidence.matched_exports, current_head["operation_floors"]["export"])
    return reads, exports, markings


def _pin_current(session: Session, current) -> None:
    """Pin current metadata before resolving its schema requirements.

    The refresh must follow the head's lock, so a fence pins each table once.
    """

    def pin() -> None:
        fenced(
            session,
            table_head_key(current),
            lambda: selection_head(session, current, (), operation="read"),
        )
        session.refresh(current)

    fenced(session, ("pinned", current.id), pin)


def _current_model_input_head(session: Session, table, names) -> dict:
    # Empty columns retain the canonical manifest/row-rule fence without interning
    # a transient schema tuple in this read connection. Exact fields are admitted
    # by the existing source receiver; their schema keys are checked separately.
    head = fenced(
        session,
        table_head_key(table),
        lambda: selection_head(session, table, (), operation="read"),
    )
    evidence = fenced(
        session,
        ("sources", table.id, tuple(names)),
        lambda: session.scalar(
            text(
                "SELECT lodge_pipeline_snapshot_source_evidence(:project,CAST(:sources AS jsonb))"
            ),
            {
                "project": table.project_id,
                "sources": json.dumps(
                    [{"asset_kind": "datatable", "asset_id": str(table.id), "properties": names}]
                ),
            },
        ),
    )
    for operation in ("read", "export"):
        head["operation_floors"][operation] = evidence[operation + "_tuples"]
    return head


def _rows_never_restricted(session: Session, table, current) -> bool:
    """Whether no original or current row could carry a restriction of its own.

    The table and column restrictions checked around this call are then the
    only ones, so an original row needs no current copy to look them up from.
    """
    tables = sorted({str(table.id), str(current.id)})
    return fenced(
        session,
        ("rows_never_restricted", *tables),
        lambda: session.scalar(
            text("SELECT lodge_table_rows_never_restricted(:project,CAST(:tables AS uuid[]))"),
            {"project": table.project_id, "tables": tables},
        ),
    )


def _identity_unavailable() -> ModelAdmissionError:
    return ModelAdmissionError(
        "model_input_identity_unavailable",
        "The original model input rows cannot be matched to their current restrictions. "
        "Restore the original row identities or rerun with the current input snapshot.",
        status_code=409,
    )


def _load_evidence(session: Session, key: InputEvidenceKey) -> InputEvidence | None:
    """Stored evidence for these heads; a refused lookup only means scanning again."""
    try:
        with session.begin_nested():
            return load_input_evidence(session, key)
    except DBAPIError:
        logger.warning("Model input evidence lookup refused for %s", key.digest, exc_info=True)
        return None


def _store_evidence(key: InputEvidenceKey, evidence: InputEvidence) -> None:
    """Keep the computed evidence; a failed write only costs the next reader a scan."""
    try:
        store_input_evidence(key, evidence)
    except DBAPIError:
        logger.warning("Model input evidence was not stored for %s", key.digest, exc_info=True)


def prepare_run_inputs(
    session: Session, run: ModelRun, checkpoint: Callable[[], None] = lambda: None
) -> None:
    """Run only before staging; a legacy output can never manufacture this evidence."""
    project = session.get(Project, run.project_id)
    if project is None:
        raise ModelAdmissionError(
            "model_input_unavailable", "Model project is unavailable", status_code=404
        )
    with actor_reader(session, project, run.requested_by) as reader:
        account = reader.get(User, run.requested_by)
        if account is None or not account.is_active:
            raise ModelAdmissionError(
                "model_actor_unavailable",
                "The person who started this run is unavailable",
                status_code=403,
            )

        def live_checkpoint() -> None:
            checkpoint()
            live = reader.get(ModelRun, run.id, populate_existing=True)
            if (
                live is None
                or live.cancel_requested_at is not None
                or live.lifecycle_claim_token != run.lifecycle_claim_token
            ):
                raise ModelAdmissionError(
                    "model_staging_cancelled", "Model staging was cancelled", status_code=409
                )

        current = require_run(reader, run)
        if current["captured"]:
            return
        parent_evidence = {"read_tuples": (), "export_tuples": ()}
        if run.source_model_version_id is not None:
            version = reader.get(ModelVersion, run.source_model_version_id)
            if version is None:
                raise ModelAdmissionError(
                    "model_input_unavailable",
                    "The model's code version is unavailable",
                    status_code=404,
                )
            parent_evidence = require_version(reader, version)
        user = AuthUser(
            user_id=str(account.id),
            email=account.email,
            display_name=account.display_name,
            is_admin=account.is_admin,
            tenant_id=account.tenant_id,
        )
        reads, exports, markings = _table_evidence(reader, run, user, live_checkpoint)
        markings.update(parent_evidence.get("schema_markings", ()))
        reads.update(parent_evidence["read_tuples"])
        exports.update(parent_evidence["export_tuples"])
    capture_run(session, run, read_tuples=reads, export_tuples=exports, schema_markings=markings)


def require_current_inputs(session: Session, run_ids, operation: str, *, reviewed_runs=()) -> dict:
    """Re-evaluate the same pinned population without changing its original floor."""
    from backend.core.middleware.principal_context import get_access_principal
    from backend.core.tables.access.resolve import current_scope

    principal = get_access_principal()
    if principal is None or principal.kind != "user":
        raise PermissionError("Current model input reader is required")
    account = session.get(User, uuid.UUID(principal.principal_id))
    if account is None or not account.is_active:
        raise ModelAdmissionError("model_reader_unavailable", "Reader unavailable", status_code=403)
    user = AuthUser(
        user_id=str(account.id),
        email=account.email,
        display_name=account.display_name,
        is_admin=account.is_admin,
        tenant_id=account.tenant_id,
    )
    current_reads: set[str] = set()
    current_exports: set[str] = set()
    current_markings: set[str] = set()
    schema_tables: set[str] = set()
    reviewed = {str(value) for value in reviewed_runs}
    for identity in run_ids:
        run = session.get(ModelRun, uuid.UUID(str(identity)))
        if run is None:
            raise ModelAdmissionError(
                "model_input_unavailable", "Original run unavailable", status_code=403
            )
        try:
            reads, exports, markings = _table_evidence(
                session,
                run,
                user,
                lambda: None,
                retained=True,
                migration_review=str(run.id) in reviewed,
                checked_tables=schema_tables,
            )
        except InvalidRowProvenance:
            raise ModelAdmissionError(
                "model_input_evidence_invalid",
                "The original input row authentication is invalid. Restore its verified snapshot.",
                status_code=409,
            ) from None
        except _InputsHidden:
            raise ModelInputsRestricted() from None
        except PermissionError:
            raise ModelAdmissionError(
                "model_input_unavailable", "Original model inputs are unavailable", status_code=403
            ) from None
        except DBAPIError as exc:
            code = getattr(exc.orig, "pgcode", None)
            if code == "55000":
                raise ModelAdmissionError(
                    "model_input_changed",
                    "The input classification is changing. Complete its access rule job and retry.",
                    status_code=409,
                ) from None
            if code == "42501":
                raise ModelAdmissionError(
                    "model_input_unavailable",
                    "Original model inputs are unavailable",
                    status_code=403,
                ) from None
            raise
        current_reads.update(reads)
        current_exports.update(exports)
        current_markings.update(markings)
        cleared = {
            str(value)
            for value in session.scalars(
                text("SELECT lodge_principal_cleared_markings(:project)"),
                {"project": run.project_id},
            )
        }
        if not markings <= cleared:
            raise ModelInputsRestricted()
        scope = current_scope(session, run.project_id)
        if any(
            not scope.sees_tuple(value)
            for value in reads | (exports if operation == "export" else set())
        ):
            raise ModelInputsRestricted()

    return {
        "read_tuples": current_reads,
        "export_tuples": current_exports,
        "schema_markings": current_markings,
        "schema_tables": schema_tables,
    }
