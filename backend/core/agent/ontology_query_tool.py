"""Ontology query tool for the Lodge agent."""

import asyncio
import copy
import uuid
from contextlib import ExitStack
from typing import Any

from backend.core.agent._source_refs import source_ref
from backend.core.agent.contracts import Tool
from backend.core.agent.loop.model_payload import PageSpec
from backend.core.agent.ontology_project_argument import target_project
from backend.core.agent.ontology_query_catalog import readable_project_catalog
from backend.core.agent.ontology_query_disclosure import (
    agent_page,
    entity_entry,
    timeseries_not_found,
)
from backend.core.agent.ontology_query_refs import parse_entity_ids, read_entity_refs
from backend.core.agent.ontology_query_schema import QUERY_ONTOLOGY_SCHEMA
from backend.core.agent.ontology_query_timeseries import (
    MAX_TIMESERIES_ENTITIES,
    parse_as_of,
    read_timeseries_for_agent,
)
from backend.core.authz.capabilities import Capability
from backend.core.authz.resolver import resolve_project_authz
from backend.core.ontology.owner_scope import owner_main_scope

DEFAULT_AGENT_RELATIONSHIP_LIMIT = 10
MAX_AGENT_RELATIONSHIP_LIMIT = 50


class QueryOntologyTool(Tool):
    """Query the project's entity knowledge graph."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
        auth_user: Any | None = None,
    ):
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "query_ontology"

    def requires_source_refs(self) -> bool:
        return True

    def history_token_budget(self) -> int | None:
        return 10_000

    def paged_collections(self) -> dict[str, PageSpec]:
        return {
            "entities": PageSpec(
                path="entities",
                carry_params=(
                    "project_id",
                    "entity_type",
                    "name_query",
                    "include_relationships",
                    "as_of",
                    "relationship_limit",
                    "include_timeseries",
                    "timeseries_property",
                    "timeseries_start",
                    "timeseries_end",
                    "timeseries_granularity",
                    "include_operations",
                    "property_filters",
                ),
            )
        }

    def schema(self) -> dict:
        return copy.deepcopy(QUERY_ONTOLOGY_SCHEMA)

    def _execute_sync(self, tool_input: dict) -> Any:
        from backend.modules.ontology.read_models.entity_windows import (
            relationship_read_model_window_for_entity,
        )

        # Strict tool calling fills every optional string, so an unused filter
        # arrives as "". Read as a value, an empty entity_type matches no row
        # and an ordinary question comes back empty.
        entity_type = _optional_text(tool_input.get("entity_type"))
        name_query = _optional_text(tool_input.get("name_query"))
        raw_property_filters = tool_input.get("property_filters") or []
        if raw_property_filters and not isinstance(raw_property_filters, list):
            raw_property_filters = [str(raw_property_filters)]
        limit = _bounded_int(tool_input.get("limit"), default=20, minimum=1, maximum=50)
        offset = _bounded_int(tool_input.get("offset"), default=0, minimum=0, maximum=1_000_000)
        include_rels = tool_input.get("include_relationships", False)
        include_operations = bool(tool_input.get("include_operations", False))
        relationship_limit = _bounded_int(
            tool_input.get("relationship_limit"),
            default=DEFAULT_AGENT_RELATIONSHIP_LIMIT,
            minimum=1,
            maximum=MAX_AGENT_RELATIONSHIP_LIMIT,
        )
        include_timeseries = bool(tool_input.get("include_timeseries", False))
        timeseries_property = _optional_text(tool_input.get("timeseries_property")) or ""
        requested_ids = parse_entity_ids(tool_input.get("entity_ids"))
        if isinstance(requested_ids, dict):
            return requested_ids
        try:
            as_of = parse_as_of(tool_input.get("as_of"))
        except ValueError as exc:
            # The LLM self-corrects from a structured error; never raise.
            return {
                "error": str(exc),
                "hint": "as_of accepts '2023', '2023-11-04', or an ISO datetime",
            }

        with self._session_factory() as session, ExitStack() as stack:
            from backend.core.agent.pipeline_read_evidence import begin_reader

            begin_reader(session, self._project_id)
            project_id = target_project(
                session,
                home_project_id=self._project_id,
                requested=tool_input.get("project_id"),
                auth_user=self._auth_user,
            )
            if isinstance(project_id, dict):
                return project_id
            # A project other than the one the agent is checked out in is read on
            # its own Main: the agent's branch holds nothing of another project.
            stack.enter_context(owner_main_scope(project_id, session))
            authz = resolve_project_authz(
                session,
                project_id,
                self._auth_user or self._user_id or "",
            )
            caller_capabilities = authz.capabilities if authz is not None else frozenset()
            if authz is None or Capability.ONTOLOGY_DATA_READ not in caller_capabilities:
                return {"total": 0, "entities": []}
            # Deferred import: backend.core must not import backend.modules at
            # module import time.
            from backend.modules.ontology.read_model_entities import (
                active_entities_for_project,
                project_tenant_id,
            )

            tenant_id = project_tenant_id(session, project_id)
            if tool_input.get("list_readable_projects"):
                return readable_project_catalog(
                    session, auth_user=self._auth_user, tenant_id=tenant_id
                )
            if tool_input.get("list_filterable_properties"):
                return {
                    "entity_types": self._visible_entity_types(session, project_id, tenant_id),
                    **_filterable_properties(session, project_id),
                }
            property_filters = []
            if raw_property_filters:
                from backend.modules.ontology.property_filters import (
                    parse_property_filters,
                )

                try:
                    property_filters = parse_property_filters(
                        [str(item) for item in raw_property_filters]
                    )
                except ValueError as exc:
                    # The LLM self-corrects from a structured error; never raise.
                    return {
                        "error": f"invalid property_filters: {exc}",
                        "hint": (
                            "format is key:op:value - call with "
                            "list_filterable_properties=true to see available keys"
                        ),
                    }

            def page_at(cursor: int) -> list[Any]:
                return active_entities_for_project(
                    session,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    entity_type=entity_type,
                    search_query=name_query,
                    property_filters=property_filters or None,
                    operation="agent",
                    limit=limit + 1,
                    offset=cursor,
                    # Operational records (cases, tasks, decisions) are what
                    # governed operations act on and the system of record for
                    # their own status. The world-view filter that hides them
                    # from entity browsers must not hide them from the agent,
                    # or it cannot find an operation's target and falls back
                    # to reading uploaded tables as if they were the record.
                    world_only=False,
                )

            refs: list[dict[str, Any]] | None = None
            if requested_ids:
                # Ids resolve through the identity resolver, so a merged-away id
                # answers with its survivor and a deleted one with its tombstone.
                entities, views, refs = read_entity_refs(
                    session,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    entity_ids=requested_ids,
                )
                has_more, next_offset = False, offset
            else:
                try:
                    entities, views, has_more, next_offset = agent_page(
                        session,
                        project_id,
                        page_at,
                        limit=limit,
                        offset=offset,
                        filtered_fields=frozenset(item.key for item in property_filters),
                    )
                except ValueError as exc:
                    return {
                        "error": f"invalid property_filters: {exc}",
                        "hint": ("call with list_filterable_properties=true to see available keys"),
                    }

            may_read_operation_types = Capability.OPERATION_TYPE_READ.value in caller_capabilities
            results = []
            windows: dict[Any, Any] = {}
            if include_rels:
                windows = {
                    e.id: relationship_read_model_window_for_entity(
                        session,
                        e.id,
                        operation="agent",
                        limit=relationship_limit,
                        as_of=as_of,
                    )
                    for e in entities
                }
            timeseries_refs_by_entity: dict[Any, Any] = {}
            if include_timeseries or timeseries_property:
                from backend.modules.ontology.timeseries.service import (
                    list_direct_observations_by_entity,
                    list_entity_timeseries_refs,
                    summarize_timeseries_sources,
                )

                timeseries_refs_by_entity = list_entity_timeseries_refs(
                    session,
                    entity_ids=[e.id for e in entities],
                    project_id=project_id,
                    tenant_id=tenant_id,
                )
                direct_observations_by_entity = list_direct_observations_by_entity(
                    session,
                    entity_ids=[e.id for e in entities],
                    tenant_id=tenant_id,
                )
            timeseries_reads_remaining = MAX_TIMESERIES_ENTITIES
            for e in entities:
                view = views[e.id]
                withheld = view["withheld_fields"]
                entry = entity_entry(view)
                entry["source_refs"] = [
                    source_ref(
                        kind="entity",
                        asset_id=e.id,
                        locator=None,
                        label=entry.get("name") or e.canonical_name,
                        edge_type="cites",
                    )
                ]
                if include_rels:
                    entry["relationships"] = windows[e.id].rows
                    entry["relationships_window"] = windows[e.id].meta()
                if include_operations and not may_read_operation_types:
                    entry["available_operations_withheld"] = (
                        "operation.type.read required to list this record's operations"
                    )
                elif include_operations:
                    from backend.modules.ontology.operations import (
                        approval_outcome,
                        available_operation_types_for_entity,
                    )

                    entry["available_operations"] = [
                        {
                            "id": str(operation_type.id),
                            "name": operation_type.name,
                            "display_name": operation_type.display_name,
                            "description": operation_type.description,
                            "parameter_schema": operation_type.parameter_schema,
                            "approval_policy": operation_type.approval_policy,
                            "side_effect_kind": operation_type.side_effect_kind,
                            "on_approval": approval_outcome(operation_type),
                        }
                        for operation_type in available_operation_types_for_entity(
                            session,
                            entity=e,
                        )
                    ]
                if include_timeseries or timeseries_property:
                    entry["timeseries_properties"] = [
                        {
                            "property": summary.property_name,
                            "value_type": summary.value_type,
                            "timestamp_column": summary.timestamp_column,
                            "value_column": summary.value_column,
                            "datatable_id": (
                                str(summary.datatable_id)
                                if summary.datatable_id is not None
                                else None
                            ),
                            "source_kind": summary.source_kind,
                            "source_count": summary.source_count,
                        }
                        # Collapsed, so a merged entity reads as one timeline
                        # per property here and one series on read, instead of
                        # the agent seeing the same property listed N times.
                        for summary in summarize_timeseries_sources(
                            timeseries_refs_by_entity.get(e.id, []),
                            direct_observations_by_entity.get(e.id, []),
                            project_id=e.project_id,
                        )
                        if summary.property_name not in withheld
                    ]
                if timeseries_property:
                    if timeseries_property in withheld:
                        entry["timeseries"] = timeseries_not_found(timeseries_property)
                    elif timeseries_reads_remaining > 0:
                        timeseries_reads_remaining -= 1
                        entry["timeseries"] = read_timeseries_for_agent(
                            session,
                            entity=e,
                            property_name=timeseries_property,
                            tenant_id=tenant_id,
                            tool_input=tool_input,
                        )
                    else:
                        entry["timeseries"] = {
                            "skipped": (
                                f"series read capped at {MAX_TIMESERIES_ENTITIES} "
                                "entities per call; narrow the entity match"
                            )
                        }
                results.append(entry)

            response: dict[str, Any] = {
                "total": len(results),
                "entities": results,
                "offset": offset,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
            }
            if refs is not None:
                response["refs"] = refs
            elif not results and offset == 0:
                # A guessed type name ("store", "organization") is the usual
                # reason a first page is empty; the model can only correct it
                # when told which types exist for this caller.
                response["available_entity_types"] = self._visible_entity_types(
                    session, project_id, tenant_id
                )
            return response

    def _visible_entity_types(
        self, session: Any, project_id: uuid.UUID, tenant_id: Any
    ) -> list[dict[str, Any]]:
        """Entity types with counts of the records the agent may disclose.

        Counted over the listing's own visibility, minus the records the
        ``agent`` operation withholds, so a type the caller cannot see is never
        named and a count never exceeds what paging the type would return.
        Operational types are labelled so the agent can tell process records
        apart from resolved real-world entities.
        """
        from backend.modules.ontology.entity_visibility import entity_visibility
        from backend.modules.ontology.identity_resolution.type_scope import (
            non_world_entity_types,
        )

        counts = entity_visibility(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            operation="agent",
            world_only=False,
        ).counts_by_type()
        operational = non_world_entity_types(session, tenant_id=tenant_id, project_id=project_id)
        return [
            {
                "entity_type": name,
                "count": count,
                "stratum": "operational" if name in operational else "world",
            }
            for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        ]

    async def execute(self, tool_input: dict) -> Any:
        return await asyncio.to_thread(self._execute_sync, tool_input)

    def is_read_only(self) -> bool:
        return True


def _filterable_properties(session: Any, project_id: uuid.UUID) -> dict[str, Any]:
    """Filterable keys, with observed values only for a reader of every record.

    Observed values and counts aggregate every record of the project, so they
    are shown only when no record or field is restricted for this person under
    any operation. Anyone else gets the keys they hold an agent-usable value of.
    """
    from backend.modules.ontology.property_values.facets import (
        project_property_facet_schema,
        project_property_facets,
    )
    from backend.modules.permissions.data_access.shared_reads import (
        unrestricted_project_access,
    )

    if unrestricted_project_access(session, project_id):
        return project_property_facets(session, project_id, operation="agent")
    return project_property_facet_schema(session, project_id, operation="agent")


def _bounded_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return min(max(parsed, minimum), maximum)


def _optional_text(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None
