"""Bind each materialization write to its saved initiator and exact source pin."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.db.lock_contention import LockContended, is_lock_contention
from backend.core.ontology.branch_change_tracking import BRANCH_LEDGER_WRITER
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.core.runtime import RunDeadlineExceeded, RunLeaseLost
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.projection.materialization_progress import MaterializationCancelled
from backend.modules.ontology.projection.materialization_run_kind import MATERIALIZATION_RUN_KIND
from backend.modules.ontology.tabular_mapping.materialization.entity_flush import (
    chunked_entity_flush_listener,
)
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer, persisted_actor

_BINDING = "lodge_materialization_input_writer"


class MaterializationInputContended(LockContended):
    """Retry the same run after another transaction releases its input fence."""


@contextmanager
def _contended_retries(message: str) -> Iterator[None]:
    """Hand the run back to its queue when a lock wait in this block is lost."""
    try:
        yield
    except DBAPIError as exc:
        if is_lock_contention(exc):
            raise MaterializationInputContended(message) from exc
        raise


@dataclass(frozen=True)
class MaterializationInputBinding:
    run_id: uuid.UUID
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    branch_id: uuid.UUID | None
    mapping_id: uuid.UUID
    table_id: uuid.UUID
    transaction_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    lease_token: uuid.UUID | None
    materialization_id: uuid.UUID | None

    def check(self, session: Session) -> None:
        with session.no_autoflush:
            row = session.execute(
                text(
                    "SELECT project_id,tenant_id,project_branch_id,mapping_id,datatable_id,"
                    "source_transaction_id,actor_id,lease_token,status,"
                    "cancel_requested_at IS NOT NULL AS cancelled, "
                    "deadline_at<=statement_timestamp() AS deadline_exceeded, "
                    "(lease_token IS NULL OR "
                    "lease_expires_at>statement_timestamp()) AS live "
                    "FROM tabular_ontology_materialization_runs WHERE id=:id"
                ),
                {"id": self.run_id},
            ).one_or_none()
        expected = (
            self.project_id,
            self.tenant_id,
            self.branch_id,
            self.mapping_id,
            self.table_id,
            self.transaction_id,
            self.actor_id,
            self.lease_token,
        )
        if (
            row is None
            or tuple(row[:8]) != expected
            or row.status
            not in {
                "running",
                "stalled",
            }
        ):
            raise RunLeaseLost("Materialization input ownership or source revision changed")
        if row.cancelled:
            raise MaterializationCancelled("Materialization was cancelled")
        if row.deadline_exceeded:
            raise RunDeadlineExceeded("Materialization exceeded its saved deadline")
        if not row.live:
            raise RunLeaseLost("Materialization input lease expired")
        if self.actor_id is not None:
            with session.no_autoflush:
                persisted_actor(session, self.project_id, self.actor_id)
        if self.materialization_id is not None and not session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM asset_materializations a WHERE a.id=:id "
                "AND a.project_id=:p AND a.tenant_id IS NOT DISTINCT FROM :tenant "
                "AND a.asset_kind='datatable' AND a.asset_id=:table "
                "AND a.metadata_json->>'transaction_id'=:transaction)"
            ),
            {
                "id": self.materialization_id,
                "p": self.project_id,
                "tenant": self.tenant_id,
                "table": self.table_id,
                "transaction": str(self.transaction_id) if self.transaction_id else None,
            },
        ):
            raise PermissionError("Materialization source evidence is unavailable")


# A leased run waits in line for the project fence, as long as it waits for any
# lock. The other fence users (access refreshes, table reads) block on it, so
# they queue in Postgres and take it the moment it is released. A run that only
# tried the lock lost every release to them and went back to the dispatch
# queue, over and over while the contention lasted. The
# wait stays within the run kind's lock bound because the run keeps every lock
# it already took while it waits.
_FENCE_WAIT = MATERIALIZATION_RUN_KIND.lock_timeout


def _wait_for_project_fence(session: Session, project_id: uuid.UUID) -> None:
    previous = session.scalar(text("SELECT current_setting('lock_timeout')"))
    # Like a contended row lock below, the work transaction is then aborted and
    # the actor hands the run back to its queue.
    with _contended_retries("Access input rules are still changing; retrying this run"):
        session.execute(
            text("SELECT set_config('lock_timeout', :wait, true)"),
            {"wait": f"{int(_FENCE_WAIT.total_seconds() * 1000)}ms"},
        )
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
            {"p": project_id},
        )
    session.execute(
        text("SELECT set_config('lock_timeout', :previous, true)"), {"previous": previous}
    )


def _fence_project_inputs(
    session: Session, project_id: uuid.UUID, kind: str, *, leased: bool
) -> None:
    # Only the owner worker may infer that no rule watches this project.
    # Runtime callers cannot use their metadata RLS result as that proof.
    governed = session.scalar(
        text(
            "SELECT NOT (SELECT r.rolsuper OR r.rolbypassrls OR "
            "pg_has_role(r.oid,c.relowner,'USAGE') FROM pg_roles r JOIN pg_class c "
            "ON c.oid='access_rules'::regclass WHERE r.rolname=current_user) OR "
            "EXISTS(SELECT 1 FROM access_rules WHERE project_id=:p AND enabled "
            "AND coalesce(definition->>'target','record')<>'table_rows' AND "
            "((:kind='*' AND watch_kinds && ARRAY['entity','relationship']) OR "
            ":kind=ANY(watch_kinds) OR (:kind IN ('*','asset_edge') AND "
            "jsonb_path_exists(definition,'$.** ? (@.domain == \"lineage\")'))))"
        ),
        {"p": project_id, "kind": kind},
    )
    if not governed or session.scalar(
        text("SELECT pg_try_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
        {"p": project_id},
    ):
        return
    if not leased:
        # A caller without a lease may be serving a request, so it never waits.
        raise MaterializationInputContended("Access input rules are changing; retrying this run")
    _wait_for_project_fence(session, project_id)


def prepare_materialization_run_inputs(
    session: Session, run: TabularOntologyMaterializationRun
) -> None:
    """Take the scheduling fence before creating projection/source audit metadata."""
    _fence_project_inputs(session, run.project_id, "*", leased=run.lease_token is not None)


def prepare_materialization_input_selection(session: Session, kind: str) -> None:
    """Acquire the governance fence before a materialization takes target-row locks."""
    binding = session.info.get(_BINDING)
    if binding is None:
        return
    if not isinstance(binding, MaterializationInputBinding):
        raise PermissionError("Invalid materialization input binding")
    binding.check(session)
    _fence_project_inputs(session, binding.project_id, kind, leased=binding.lease_token is not None)


@contextmanager
def materialization_input_write(
    session: Session, kind: str, target_ids: Iterable[uuid.UUID]
) -> Iterator[None]:
    """Renew exact input receipts immediately around one real write statement."""
    binding = session.info.get(_BINDING)
    if binding is None:
        yield
        return
    if not isinstance(binding, MaterializationInputBinding):
        raise PermissionError("Invalid materialization input binding")
    prepare_materialization_input_selection(session, kind)
    identifiers = tuple(target_ids)
    table = {
        "entity": "entities",
        "relationship": "entity_relationships",
        "asset_edge": "asset_edges",
    }.get(kind)
    if table is None:
        raise PermissionError("Unsupported materialization input kind")
    project = "AND target.project_id=:p " if kind != "asset_edge" else ""
    with _contended_retries("Access input rows are changing; retrying this run"):
        for start in range(0, len(identifiers), 5000):
            session.execute(
                text(
                    f"SELECT target.id FROM {table} target "
                    "WHERE target.id=ANY(CAST(:ids AS uuid[])) "
                    "AND target.tenant_id IS NOT DISTINCT FROM :tenant "
                    + project
                    + "AND "
                    + same_scope_sql("target.project_branch_id", ":branch", left_table=table)
                    + " FOR NO KEY UPDATE NOWAIT"
                ),
                {
                    "ids": list(identifiers[start : start + 5000]),
                    "p": binding.project_id,
                    "tenant": binding.tenant_id,
                    "branch": binding.branch_id,
                },
            ).all()
    with ExitStack() as scopes:
        scopes.enter_context(selected_branch_scope(binding.branch_id))
        # The writer takes the project access lock itself, also where the fence
        # above saw no rule watching this kind, such as lineage at completion.
        with _contended_retries("Access input rules are changing; retrying this run"):
            scopes.enter_context(
                grant_input_writer(
                    session,
                    binding.project_id,
                    binding.actor_id,
                    kind=kind,
                    target_ids=identifiers,
                    mapping_id=binding.mapping_id,
                    materialization_id=binding.materialization_id,
                    run_id=binding.run_id,
                    lease_token=binding.lease_token,
                )
            )
        yield


@contextmanager
def materialization_input_rows(
    session: Session, kind: str, rows: Sequence[Mapping[str, Any]]
) -> Iterator[None]:
    binding = session.info.get(_BINDING)
    if isinstance(binding, MaterializationInputBinding) and any(
        row.get("project_id") != binding.project_id
        or row.get("tenant_id") != binding.tenant_id
        or row.get("project_branch_id") != binding.branch_id
        for row in rows
    ):
        raise PermissionError("Materialization output belongs to another scope")
    with materialization_input_write(session, kind, (row["id"] for row in rows)):
        yield


@contextmanager
def _installed_binding(session: Session, binding: MaterializationInputBinding) -> Iterator[None]:
    previous = session.info.get(_BINDING)
    if previous is not None:
        if previous != binding:
            raise PermissionError("A different materialization already owns this writer")
        yield
        return
    binding.check(session)
    active_flush: ExitStack | None = None

    def finish_flush(*_args: object) -> None:
        nonlocal active_flush
        if active_flush is not None:
            active_flush.close()
            active_flush = None

    def begin_flush(current: Session, *_args: object) -> None:
        nonlocal active_flush
        finish_flush()
        grouped: dict[str, set[uuid.UUID]] = {}
        for value in (*current.new, *current.dirty, *current.deleted):
            if not isinstance(value, (Entity, EntityRelationship)):
                continue
            kind = "entity" if isinstance(value, Entity) else "relationship"
            if value.project_id != binding.project_id or value.tenant_id != binding.tenant_id:
                raise PermissionError("Materialization output belongs to another scope")
            grouped.setdefault(kind, set()).add(value.id)
        scopes = ExitStack()
        try:
            for kind, identifiers in grouped.items():
                scopes.enter_context(materialization_input_write(current, kind, identifiers))
        except BaseException:
            scopes.close()
            raise
        active_flush = scopes

    @contextmanager
    def authorize_ledger(
        project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        branch_id: uuid.UUID,
        resources: Iterable[tuple[str, uuid.UUID]],
    ) -> Iterator[None]:
        if (project_id, tenant_id, branch_id) != (
            binding.project_id,
            binding.tenant_id,
            binding.branch_id,
        ):
            raise PermissionError("Materialization branch changes belong to another scope")
        grouped: dict[str, set[uuid.UUID]] = {}
        for kind, identifier in resources:
            if kind in {"entity", "relationship"}:
                grouped.setdefault(kind, set()).add(identifier)
        with ExitStack() as scopes:
            for kind, identifiers in grouped.items():
                scopes.enter_context(materialization_input_write(session, kind, identifiers))
            yield

    session.info[_BINDING] = binding
    if binding.branch_id is not None:
        session.info[BRANCH_LEDGER_WRITER] = authorize_ledger
    # Registered after ``begin_flush``: the chunked writer runs inside the
    # input fence that callback opens for every dirty entity.
    listeners = (
        ("before_flush", begin_flush),
        ("before_flush", chunked_entity_flush_listener(binding.check)),
        ("after_flush_postexec", finish_flush),
        ("after_soft_rollback", finish_flush),
    )
    for name, callback in listeners:
        event.listen(session, name, callback)
    try:
        yield
    finally:
        finish_flush()
        for name, callback in listeners:
            event.remove(session, name, callback)
        session.info.pop(_BINDING, None)
        if binding.branch_id is not None:
            session.info.pop(BRANCH_LEDGER_WRITER, None)


@contextmanager
def bind_materialization_input_writer(
    session: Session, run: TabularOntologyMaterializationRun, envelope: ProjectionEnvelope
) -> Iterator[None]:
    """Enroll only the actual saved run and canonical projection source."""
    if (
        envelope.project_id != run.project_id
        or envelope.tenant_id != run.tenant_id
        or envelope.source.asset_kind.value != "datatable"
        or envelope.source.asset_id != run.datatable_id
        or envelope.project_branch_id != run.project_branch_id
        or envelope.actor_id != run.actor_id
    ):
        raise PermissionError("Projection does not match its saved materialization")
    binding = MaterializationInputBinding(
        run.id,
        run.project_id,
        run.tenant_id,
        run.project_branch_id,
        run.mapping_id,
        run.datatable_id,
        run.source_transaction_id,
        run.actor_id,
        run.lease_token,
        envelope.source.materialization_id,
    )
    with _installed_binding(session, binding):
        yield


@contextmanager
def materialization_side_input_writer(
    source: Session,
    destination: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> Iterator[None]:
    """Revalidate the same immutable binding on a fenced side connection."""
    binding = source.info.get(_BINDING)
    if (
        not isinstance(binding, MaterializationInputBinding)
        or binding.run_id != run_id
        or binding.lease_token != lease_token
    ):
        raise PermissionError("Materialization side write has no saved source binding")
    with _installed_binding(destination, binding):
        yield
