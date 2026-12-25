"""Issue exact protected-input proofs at ordinary authenticated ORM write sites.

A branch ledger row (``project_branch_changes``) is a protected input too: a
tombstone hides a Main record in the branch and dropping a working copy removes
the branch's record, so the database guards the ledger exactly as it guards the
content row (``guard_branch_access_input``). Each ledger statement that inserts,
removes, or rewrites a guarded column is proved for the record it names,
``<resource_kind>:<resource_id>``, the target that guard checks. Ledger rows
changed through the unit of work (staging, rebase and revert bookkeeping) only
touch unguarded columns, which the guard ignores.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from types import SimpleNamespace
from typing import Any

from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session as OrmSession
from sqlmodel import Session, col

from backend.core.middleware.principal_context import get_access_principal, in_http_request


def _actor() -> uuid.UUID | None:
    principal = get_access_principal()
    if not in_http_request() or principal is None or principal.kind != "user":
        return None
    return uuid.UUID(principal.principal_id)


def _kind(model: type) -> str | None:
    from backend.modules.assets.registry import resolve_table_to_kind

    table = getattr(model, "__tablename__", "")
    if table == "asset_edges":
        return "asset_edge"
    if table == "entity_identifier_claims":
        return "identifier_input"
    module = resolve_table_to_kind(table)
    return module.kind.value if module is not None else None


#: The ledger columns ``guard_branch_access_input`` compares; it ignores any other change.
_LEDGER_GUARDED_COLUMNS = frozenset(
    {
        "project_id",
        "tenant_id",
        "branch_id",
        "resource_kind",
        "resource_id",
        "logical_resource_id",
        "change_type",
    }
)


def _ledger_batches(
    rows: Iterable[Mapping[str, Any]], batches: dict[tuple[uuid.UUID, str], set[uuid.UUID]]
) -> None:
    """Each ledger row's record, keyed by its project and resource kind."""

    for row in rows:
        project, kind, identifier = (
            row.get("project_id"),
            row.get("resource_kind"),
            row.get("resource_id"),
        )
        if project is not None and kind is not None and identifier is not None:
            batches[project, str(kind)].add(identifier)


def _updates_guarded_ledger_columns(execution: Any) -> bool:
    parameters = execution.parameters
    rows = parameters if isinstance(parameters, list) else [parameters or {}]
    names = {getattr(key, "key", key) for key in execution.statement._values or {}}
    names.update(name for row in rows if isinstance(row, Mapping) for name in row)
    return not names.isdisjoint(_LEDGER_GUARDED_COLUMNS)


def _endpoints(values: Mapping[str, Any]) -> set[uuid.UUID]:
    """The records a link joins; it inherits their access when it is written."""
    named = (values.get("from_entity_id"), values.get("to_entity_id"))
    return {identifier for identifier in named if identifier is not None}


def _authorize(
    session: Session,
    batches: dict[tuple[uuid.UUID, str], set[uuid.UUID]],
    linked: Mapping[uuid.UUID, set[uuid.UUID]] | None = None,
) -> None:
    from backend.modules.permissions.data_access.grant_inputs import authorize_grant_inputs

    actor = _actor()
    if actor is None:
        return
    with session.no_autoflush:
        for (project, kind), identifiers in batches.items():
            authorize_grant_inputs(
                session,
                project,
                actor,
                kind=kind,
                target_ids=identifiers,
                linked_entity_ids=(linked or {}).get(project, ()) if kind == "relationship" else (),
            )


def _asset_kind(value: Any) -> str:
    return str(getattr(value, "value", value))


def _edge_batches(
    session: Session, rows: list[Any], batches: dict[tuple[uuid.UUID, str], set[uuid.UUID]]
) -> None:
    from backend.modules.assets.registry import model_for

    wanted: dict[str, set[uuid.UUID]] = defaultdict(set)
    for row in rows:
        for direction in ("upstream", "downstream"):
            wanted[_asset_kind(getattr(row, f"{direction}_kind"))].add(
                getattr(row, f"{direction}_id")
            )
    projects = {}
    with session.no_autoflush:
        for kind, identifiers in wanted.items():
            model: Any = model_for(kind)
            if not hasattr(model, "project_id"):
                continue
            for identifier, project in session.execute(
                select(model.id, model.project_id).where(model.id.in_(identifiers))
            ):
                projects[kind, identifier] = project
    for row in rows:
        for direction in ("upstream", "downstream"):
            project = projects.get(
                (_asset_kind(getattr(row, f"{direction}_kind")), getattr(row, f"{direction}_id"))
            )
            if project is not None:
                batches[project, "asset_edge"].add(row.id)


def _insert_rows(execution: Any) -> list[dict[str, Any]]:
    parameters = execution.parameters
    if isinstance(parameters, list):
        return parameters
    if isinstance(parameters, dict):
        return [parameters]
    values = execution.statement.compile().params
    grouped: dict[str, dict[str, Any]] = defaultdict(dict)
    for key, value in values.items():
        match = re.fullmatch(r"(.+)_m([0-9]+)", key)
        grouped[match[2] if match else "0"][match[1] if match else key] = value
    return list(grouped.values())


@event.listens_for(OrmSession, "before_flush")
def _authorize_flush(session: Session, _context: Any, _instances: Any) -> None:
    if _actor() is None:
        return
    batches: dict[tuple[uuid.UUID, str], set[uuid.UUID]] = defaultdict(set)
    rows = {
        id(row): row for group in (session.new, session.dirty, session.deleted) for row in group
    }
    identifier_entities: set[uuid.UUID] = set()
    linked: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    edges = []
    for row in rows.values():
        kind = _kind(type(row))
        identifier = getattr(row, "id", None)
        if kind is None or identifier is None:
            continue
        if kind == "identifier_input":
            entity_id = getattr(row, "entity_id", None)
            if entity_id is not None:
                identifier_entities.add(entity_id)
            identifier_entities.update(
                value for value in inspect(row).attrs.entity_id.history.deleted if value is not None
            )
            continue
        if kind == "asset_edge":
            edges.append(row)
        elif (project := getattr(row, "project_id", None)) is not None:
            batches[project, kind].add(identifier)
            if kind == "relationship":
                linked[project] |= _endpoints(vars(row))
    _edge_batches(session, edges, batches)
    if identifier_entities:
        from backend.models.knowledge.entities import Entity

        with session.no_autoflush:
            for project, identifier in session.execute(
                select(col(Entity.project_id), col(Entity.id)).where(
                    col(Entity.id).in_(identifier_entities)
                )
            ):
                batches[project, "entity"].add(identifier)
    _authorize(session, batches, linked)


def _authorize_ledger_statement(execution: Any, model: Any) -> None:
    """Prove the records a statement on the branch ledger inserts, changes or removes."""

    batches: dict[tuple[uuid.UUID, str], set[uuid.UUID]] = defaultdict(set)
    if execution.is_insert:
        _ledger_batches(_insert_rows(execution), batches)
    elif execution.is_update and not _updates_guarded_ledger_columns(execution):
        return
    else:
        parameters = execution.parameters
        query = select(model.project_id, model.resource_kind, model.resource_id).where(
            *execution.statement._where_criteria
        )
        if isinstance(parameters, list):
            # A bulk write by primary key names its rows only in the parameters.
            identifiers = [row.get("id") for row in parameters if isinstance(row, Mapping)]
            if None in identifiers or len(identifiers) != len(parameters):
                return
            query = query.where(model.id.in_(identifiers))
        elif not execution.statement._where_criteria:
            # Nothing narrows the statement; the database guard decides unproved.
            return
        with execution.session.no_autoflush:
            rows = execution.session.execute(
                query,
                parameters if isinstance(parameters, dict) else None,
            ).mappings()
            _ledger_batches(rows, batches)
    _authorize(execution.session, batches)


@event.listens_for(OrmSession, "do_orm_execute")
def _authorize_bulk(execution: Any) -> None:
    if _actor() is None or not (execution.is_insert or execution.is_update or execution.is_delete):
        return
    mapper = execution.bind_mapper
    model = mapper.class_ if mapper is not None else None
    if model is None:
        return
    if getattr(model, "__tablename__", "") == "project_branch_changes":
        _authorize_ledger_statement(execution, model)
        return
    if (kind := _kind(model)) is None:
        return
    parameters = execution.parameters
    batches: dict[tuple[uuid.UUID, str], set[uuid.UUID]] = defaultdict(set)
    if execution.is_insert:
        linked: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
        rows = _insert_rows(execution)
        if kind == "asset_edge":
            edges = [
                SimpleNamespace(**row)
                for row in rows
                if all(
                    field in row
                    for field in (
                        "id",
                        "upstream_kind",
                        "upstream_id",
                        "downstream_kind",
                        "downstream_id",
                    )
                )
            ]
            _edge_batches(execution.session, edges, batches)
        else:
            for row in rows:
                identifier = row.get("entity_id" if kind == "identifier_input" else "id")
                if row.get("project_id") is not None and identifier is not None:
                    batches[
                        row["project_id"], "entity" if kind == "identifier_input" else kind
                    ].add(identifier)
                    if kind == "relationship":
                        linked[row["project_id"]] |= _endpoints(row)
        _authorize(execution.session, batches, linked)
        return
    if kind == "asset_edge":
        with execution.session.no_autoflush:
            rows = list(
                execution.session.scalars(
                    select(model).where(*execution.statement._where_criteria),
                    parameters if isinstance(parameters, dict) else None,
                )
            )
        _edge_batches(execution.session, rows, batches)
        _authorize(execution.session, batches)
        return
    if not hasattr(model, "project_id"):
        return
    identifier = model.entity_id if kind == "identifier_input" else model.id
    target_kind = "entity" if kind == "identifier_input" else kind
    query = select(model.project_id, identifier).where(*execution.statement._where_criteria)
    parameters = execution.parameters
    if isinstance(parameters, list):
        identifiers = [row["id"] for row in parameters if isinstance(row, dict) and "id" in row]
        if len(identifiers) == len(parameters):
            query = query.where(model.id.in_(identifiers))
    with execution.session.no_autoflush:
        for project, identifier in execution.session.execute(
            query, parameters if isinstance(parameters, dict) else None
        ):
            batches[project, target_kind].add(identifier)
    _authorize(execution.session, batches)
