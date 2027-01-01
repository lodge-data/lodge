"""Save a checked plan: types, links and mappings, in one transaction.

Each step goes through the validators every author uses, inside its own
savepoint, so one mistake does not hide the next. The caller commits only when
nothing was wrong.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.agent.ontology_workspace.definition_helpers import (
    _entity_type_create_kwargs,
    _entity_type_update_kwargs,
)
from backend.core.agent.record_setup.plan import PlannedLink, PlannedType, Problems
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.entity_types import create_type_definition, update_type_definition
from backend.modules.ontology.entity_types.crud import get_type_definition_by_name
from backend.modules.ontology.overlap import overlapping_relationship_types
from backend.modules.ontology.relationship_types import create_relationship_type
from backend.modules.ontology.tabular_mapping import create_manual_tabular_mapping
from backend.modules.ontology.tabular_mapping.common import schema_fingerprint
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    require_readable_foreign_targets,
)


@dataclass
class SavedPlan:
    """What a plan saved, with each mapping after the ones it links to."""

    created_types: list[EntityTypeDefinition] = field(default_factory=list)
    updated_types: list[EntityTypeDefinition] = field(default_factory=list)
    created_links: list[RelationshipTypeDefinition] = field(default_factory=list)
    mappings: list[tuple[PlannedType, TabularOntologyMapping]] = field(default_factory=list)
    new_mappings: list[TabularOntologyMapping] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class _Target:
    """The records a link points at."""

    keys: dict[str, Any]
    key: list[str]


class PlanWriter:
    def __init__(
        self,
        session: Session,
        *,
        project: Project,
        actor_id: uuid.UUID | None,
        reader: AuthUser | uuid.UUID | None,
        problems: Problems,
    ) -> None:
        self._session = session
        self._project = project
        self._actor_id = actor_id
        self._reader = reader
        self._problems = problems
        self._saved = SavedPlan()

    def save(self, plan: list[PlannedType]) -> SavedPlan:
        """Save everything that can be; problems say what could not."""
        ready = [item for item in plan if self._attempt(item.label, lambda i=item: self._type(i))]
        known = {item.name for item in ready}
        failed = {item.name for item in plan} - known
        linked: list[PlannedType] = []
        for item in ready:
            results = [
                self._attempt(
                    f"{item.label}.links ({link.name})", lambda i=item, k=link: self._link(i, k)
                )
                # The type it points at has its own problem to fix first.
                for link in item.links
                if link.to not in failed
            ]
            if all(results) and len(results) == len(item.links):
                linked.append(item)
        for item in _targets_first(linked):
            self._attempt(item.label, lambda i=item: self._mapping(i, plan))
        return self._saved

    def _attempt(self, where: str, step: Callable[[], None]) -> bool:
        try:
            with self._session.begin_nested():
                step()
        except HTTPException as exc:
            self._problems.add(where, str(exc.detail))
            return False
        except (ValueError, LookupError) as exc:
            self._problems.add(where, str(exc))
            return False
        return True

    # -- record types ------------------------------------------------------

    def _type(self, item: PlannedType) -> None:
        session, project = self._session, self._project
        settings = {**item.settings, "display_name": item.display_name, "icon": item.icon}
        row = get_type_definition_by_name(
            session, tenant_id=project.tenant_id, project_id=project.id, name=item.name
        )
        if row is None:
            created = create_type_definition(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                created_by=self._actor_id,
                **_entity_type_create_kwargs(
                    {**settings, "name": item.name, "properties": _unique(item.properties)}
                ),
            )
            self._saved.created_types.append(created)
            return
        if row.deprecated_at is not None:
            raise ValueError(
                f"{item.name!r} is a retired type. Bring it back with control_ontology_workspace "
                "undeprecate_entity_type, or use another name"
            )
        have = {str(prop.get("name")): prop for prop in row.properties or []}
        self._require_same_kind(item, have)
        missing = [p for p in _unique(item.properties) if str(p.get("name")) not in have]
        changes = dict(item.settings)
        if missing:
            changes["properties"] = [*(row.properties or []), *missing]
        if changes:
            updated = update_type_definition(
                session, type_id=row.id, **_entity_type_update_kwargs(changes, row)
            )
            if updated is not None and updated not in self._saved.created_types:
                self._saved.updated_types.append(updated)

    def _require_same_kind(self, item: PlannedType, have: dict[str, dict[str, Any]]) -> None:
        """A field that already exists keeps its type and its history rule."""
        differing = [
            f"{prop['name']} is {current.get('type')}"
            + (" with history" if current.get("temporal") else "")
            for prop in item.properties
            if (current := have.get(str(prop.get("name")))) is not None
            and (
                current.get("type") != prop.get("type")
                or bool(current.get("temporal")) != bool(prop.get("temporal"))
            )
        ]
        if differing:
            raise ValueError(
                f"{item.name!r} already exists and {'; '.join(differing)}. Match it, or give the "
                "new field another name"
            )

    # -- links -------------------------------------------------------------

    def _link(self, item: PlannedType, link: PlannedLink) -> None:
        session, project = self._session, self._project
        existing = session.exec(
            select(RelationshipTypeDefinition)
            .where(col(RelationshipTypeDefinition.project_id) == project.id)
            .where(col(RelationshipTypeDefinition.name) == link.name)
            .where(branch_scope_clause(RelationshipTypeDefinition))
        ).first()
        if existing is not None and existing.deprecated_at is None:
            if (existing.from_entity_type, existing.to_entity_type) != (item.name, link.to):
                raise ValueError(
                    f"a link named {link.name!r} already goes from {existing.from_entity_type} to "
                    f"{existing.to_entity_type}. Give this one another name"
                )
            return
        ours = {row.name for row in self._saved.created_links}
        overlaps = [
            row["name"]
            for row in overlapping_relationship_types(
                session,
                project_id=project.id,
                from_entity_type=item.name,
                to_entity_type=link.to,
                exclude_name=link.name,
            )
            # Two links in one plan, such as billing and shipping address, are
            # both stated on purpose.
            if row["name"] not in ours
        ]
        if overlaps and not link.distinct:
            raise ValueError(
                f"{item.name} already links to {link.to} as {', '.join(overlaps)}. Use that name, "
                "or set distinct: true if this link means something different"
            )
        self._saved.created_links.append(
            create_relationship_type(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                created_by=self._actor_id,
                name=link.name,
                display_name=link.display_name,
                from_entity_type=item.name,
                to_entity_type=link.to,
                cardinality=link.cardinality,
            )
        )

    # -- mappings ----------------------------------------------------------

    def _mapping(self, item: PlannedType, plan: list[PlannedType]) -> None:
        config = self._config(item, plan)
        current = self._active(item.table, item.name, config.get("row_filter"))
        if current is not None and _same_mapping(current, config, item.table):
            self._saved.mappings.append((item, current))
            return
        require_readable_foreign_targets(
            self._session,
            user_or_id=self._reader,
            project_id=self._project.id,
            mapping_config=config,
        )
        mapping = create_manual_tabular_mapping(
            self._session,
            datatable=item.table,
            project_id=self._project.id,
            tenant_id=self._project.tenant_id,
            actor_id=self._actor_id,
            mapping_config=config,
            title=f"{item.display_name} from {item.table.display_name}"[:256],
            proposed_by="agent",
        )
        self._session.flush()
        self._saved.mappings.append((item, mapping))
        self._saved.new_mappings.append(mapping)
        others = self._other_tables(item, plan)
        if others:
            self._saved.notes.append(
                f"{item.name} is also loaded from {', '.join(others)}. If this file replaces "
                "that table, retire the old mapping so its records do not stay beside these."
            )

    def _config(self, item: PlannedType, plan: list[PlannedType]) -> dict[str, Any]:
        plain = [entry for entry in item.fields if not entry.get("history_by")]
        dated = [entry for entry in item.fields if entry.get("history_by")]
        config: dict[str, Any] = {
            "entity_type": item.name,
            "aggregation": "time_series" if dated else "row_per_entity",
            "identity_columns": item.key,
            "identity_resolution": {
                "strategy": "deterministic_only",
                "composite_keys": [
                    {
                        "scope": "project" if item.same_across_tables else "source_asset",
                        "columns": item.key,
                    }
                ],
            },
            "property_mappings": [
                {
                    "column": entry["column"],
                    "property": entry["name"],
                    "type": entry["type"],
                    # Unstated, rows that disagree refuse the mapping instead
                    # of silently keeping the last one read.
                    **({"temporal": False} if entry.get("keep_last_row") is True else {}),
                }
                for entry in plain
            ],
            "relationship_mappings": [
                {
                    "relationship_type": link.name,
                    "source_columns": link.columns,
                    **self._target(item, link, plan),
                    **link.options,
                }
                for link in item.links
            ],
        }
        config["name_template" if "{" in item.title else "name_column"] = item.title
        if dated:
            config["time_series_properties"] = [
                {
                    "property": entry["name"],
                    "timestamp_column": entry["history_by"],
                    "value_column": entry["column"],
                    "value_type": _SERIES_TYPES.get(entry["type"], "string"),
                }
                for entry in dated
            ]
        return {**config, **item.options}

    def _target(
        self, item: PlannedType, link: PlannedLink, plan: list[PlannedType]
    ) -> dict[str, Any]:
        if link.options.get("target_identifier_namespace"):
            return {"target_entity_type": link.to}
        targets = [entry for entry in plan if entry.name == link.to]
        # A type loaded twice is linked where the two share a table.
        targets = [entry for entry in targets if entry.table.id == item.table.id] or targets
        target = self._planned_target(targets, item, link) or self._existing_target(link)
        if len(target.key) != len(link.columns) and "join_table_id" not in link.options:
            raise ValueError(
                f"link {link.name!r} gives {len(link.columns)} column(s) but {link.to} is keyed "
                f"by {', '.join(target.key)}. Name the matching columns in that order"
            )
        return {
            "target_entity_type": link.to,
            "target_identity_columns": target.key,
            **target.keys,
        }

    def _planned_target(
        self, targets: list[PlannedType], item: PlannedType, link: PlannedLink
    ) -> _Target | None:
        if not targets:
            return None
        if len(targets) > 1:
            raise ValueError(
                f"link {link.name!r} could mean {link.to} from "
                f"{' or '.join(entry.table.display_name for entry in targets)}. Say which with "
                "mapping_options: {target_datatable_id, target_identity_columns}"
            )
        target = targets[0]
        saved = next((row for entry, row in self._saved.mappings if entry is target), None)
        if saved is not None:
            return _Target({"target_mapping_id": str(saved.id)}, target.key)
        # A type linked to itself, or two that link to each other, has no
        # mapping yet to name; the table and type find it once it does.
        return _Target({"target_datatable_id": str(target.table.id)}, target.key)

    def _existing_target(self, link: PlannedLink) -> _Target:
        rows = self._active_for_type(link.to)
        if link.options.get("target_mapping_id") or link.options.get("target_datatable_id"):
            return _Target({}, list(link.options.get("target_identity_columns") or link.columns))
        if not rows:
            raise ValueError(
                f"link {link.name!r} points to {link.to!r}, which is not in this plan and has no "
                "table loading it. Add it to record_types"
            )
        if len(rows) > 1:
            listed = ", ".join(f"{row.id} ({row.name})" for row in rows)
            raise ValueError(
                f"{link.to!r} is loaded from {len(rows)} tables. Say which with mapping_options: "
                f"{{target_mapping_id, target_identity_columns}}: {listed}"
            )
        key = list((rows[0].mapping_config or {}).get("identity_columns") or [])
        return _Target({"target_mapping_id": str(rows[0].id)}, key)

    def _active_for_type(self, name: str) -> list[TabularOntologyMapping]:
        return list(
            self._session.exec(
                select(TabularOntologyMapping)
                .where(col(TabularOntologyMapping.project_id) == self._project.id)
                .where(col(TabularOntologyMapping.status) == "active")
                .where(col(TabularOntologyMapping.mapping_config)["entity_type"].astext == name)
                .where(branch_scope_clause(TabularOntologyMapping))
                .order_by(col(TabularOntologyMapping.created_at))
            ).all()
        )

    def _active(
        self, table: DataTable, name: str, row_filter: Any
    ) -> TabularOntologyMapping | None:
        for row in self._active_for_type(name):
            if row.datatable_id == table.id and (
                (row.mapping_config or {}).get("row_filter") or None
            ) == (row_filter or None):
                return row
        return None

    def _other_tables(self, item: PlannedType, plan: list[PlannedType]) -> list[str]:
        planned = {entry.table.id for entry in plan if entry.name == item.name}
        names = []
        for row in self._active_for_type(item.name):
            if row.datatable_id in planned:
                continue
            table = self._session.get(DataTable, row.datatable_id)
            names.append(f"{table.display_name if table else 'another table'} (mapping {row.id})")
        return names


_SERIES_TYPES = {"number": "number", "boolean": "boolean", "date": "datetime"}


def _same_mapping(
    current: TabularOntologyMapping, config: dict[str, Any], table: DataTable
) -> bool:
    """Whether the active mapping already says exactly this."""
    saved = current.mapping_config or {}
    return current.schema_fingerprint == schema_fingerprint(table) and all(
        saved.get(key) == value for key, value in config.items()
    )


def _unique(properties: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The first definition of each name; a field and a later extra may share one."""
    by_name: dict[str, dict[str, Any]] = {}
    for prop in properties:
        by_name.setdefault(str(prop.get("name")), prop)
    return list(by_name.values())


def _targets_first(plan: list[PlannedType]) -> list[PlannedType]:
    """Each type after the types it links to; a circle keeps the plan's order."""
    ordered: list[PlannedType] = []
    waiting = list(plan)
    while waiting:
        names = {item.name for item in waiting}
        ready = [
            item
            for item in waiting
            if not any(link.to in names and link.to != item.name for link in item.links)
        ] or waiting[:1]
        ordered.extend(ready)
        waiting = [item for item in waiting if not any(item is done for done in ready)]
    return ordered


__all__ = ["PlanWriter", "SavedPlan"]
