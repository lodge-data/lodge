"""Agent tool: materialize vetted records into the ontology, governed.

The research agent can crawl and vet records (e.g. parishes + staff contacts)
but had no way to WRITE them: ``propose_ontology_operation`` only acts on
existing target entities (state transitions), so brand-new Parish/Person
entities + affiliations could not be created and the agent correctly refused to
invent IDs.

This tool closes that gap. It takes a batch of entities + relationships and
commits them through the same governed manual-projection boundary the manual
graph-write API uses (``start_projection_run`` -> ``create_entity`` ->
``complete_projection_run``), so each write is lineage-backed and flows through
the project's identity resolution (dedup against existing entities). Exact
name+type matches are reused rather than duplicated, and relationship endpoints
resolve by name+type to the just-created or pre-existing entities. Nothing is
sent or state-changed here -- downstream operations (draft/send) stay gated.
"""

from __future__ import annotations

import asyncio
import copy
import uuid
from contextlib import nullcontext
from typing import Any

from backend.core.agent.contracts import Tool
from backend.core.agent.materialize_schema import MATERIALIZE_SCHEMA
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.provenance import provenance_marker, record_agent_action

# Bound one materialize call so a single tool invocation can't open an
# unbounded write loop / long transaction. Split larger sets into batches.
_MAX_RECORDS_PER_CALL = 400


class MaterializeOntologyRecordsTool(Tool):
    """Create ontology entities + relationships from vetted records, governed."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
        auth_user: Any | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "materialize_ontology_records"

    def is_read_only(self) -> bool:
        return False

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "ontology_write"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        """Counts by type, plus a sample of the actual records.

        A bare "materialize 412 entities" is not enough to judge: the
        thing that goes wrong here is materializing the *wrong type* or a
        malformed batch, and both are visible in the type breakdown and
        the first few names.
        """
        entities = tool_input.get("entities") or []
        relationships = tool_input.get("relationships") or []
        entities = entities if isinstance(entities, list) else []
        relationships = relationships if isinstance(relationships, list) else []

        parts: list[str] = []
        if entities:
            parts.append(f"{len(entities)} entit{'y' if len(entities) == 1 else 'ies'}")
        if relationships:
            plural = "" if len(relationships) == 1 else "s"
            parts.append(f"{len(relationships)} relationship{plural}")
        summary = (
            f"Materialize {' and '.join(parts)} into the ontology"
            if parts
            else "Materialize an empty ontology batch"
        )

        details: list[tuple[str, str]] = []
        if entity_types := _count_by_type(entities):
            details.append(("entity types", entity_types))
        if sample := _sample_names(entities):
            details.append(("first entities", sample))
        if rel_types := _count_by_type(relationships):
            details.append(("relationship types", rel_types))
        return ToolPreview(
            summary=summary,
            subject="ontology:materialize",
            details=details,
            # New records can be removed, but a merge triggered downstream
            # is not cleanly undone; flag the batch as needing care.
            reversible=True,
        )

    def search_hint(self) -> str | None:
        return "create entities relationships materialize ontology records"

    def schema(self) -> dict:
        return copy.deepcopy(MATERIALIZE_SCHEMA)

    async def execute(self, tool_input: dict) -> Any:
        return await asyncio.to_thread(self._run, tool_input)

    def _run(self, tool_input: dict) -> dict:
        from sqlalchemy import func
        from sqlmodel import col, select

        from backend.core.ontology.registry.core import create_entity
        from backend.core.ontology.registry.relationships import create_relationship
        from backend.models.knowledge.entities import Entity
        from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
        from backend.models.projects.projects import get_project_tenant_id
        from backend.modules.assets import AssetKind
        from backend.modules.ontology.graph_facts.projectors import (
            GRAPH_FACT_MANUAL_PROJECTOR_ID,
            GRAPH_FACT_REVIEW_STAGE_STATUSES,
        )
        from backend.modules.ontology.projection.contract import (
            REVIEW_STATUS_ACCEPTED,
            complete_projection_run,
            start_projection_run,
        )
        from backend.modules.ontology.property_writes.relationship_hints import (
            HintSource,
            relationship_hints,
        )
        from backend.modules.ontology.property_writes.schema import write_schemas_by_type
        from backend.modules.ontology.property_writes.write_plan import (
            WriteContext,
            prepare_property_write,
            refresh_after_dated_writes,
            write_dated_values,
        )
        from backend.modules.ontology.tabular_mapping.valid_time import (
            parse_valid_time_cell,
        )

        entities_in = tool_input.get("entities") or []
        rels_in = tool_input.get("relationships") or []
        if not isinstance(entities_in, list) or not entities_in:
            return {"ok": False, "error": "entities must be a non-empty list"}
        if not isinstance(rels_in, list):
            rels_in = []
        # Bound the batch at the input rather than looping unboundedly (one
        # projection envelope + write per record, all in one transaction).
        if len(entities_in) + len(rels_in) > _MAX_RECORDS_PER_CALL:
            return {
                "ok": False,
                "error": (
                    f"too many records in one call (max {_MAX_RECORDS_PER_CALL} "
                    "entities+relationships); split into batches"
                ),
            }

        created: list[dict] = []
        errors: list[str] = []
        # (type_lower, name_lower) -> entity_id, for relationship endpoint resolution.
        by_key: dict[tuple[str, str], uuid.UUID] = {}

        with self._session_factory() as session:
            tenant_id = get_project_tenant_id(session, self._project_id)

            valid_types = {
                row.name
                for row in session.exec(
                    select(EntityTypeDefinition)
                    .where(EntityTypeDefinition.project_id == self._project_id)
                    .where(col(EntityTypeDefinition.deprecated_at).is_(None))
                ).all()
            }
            schemas = write_schemas_by_type(
                session,
                project_id=self._project_id,
                tenant_id=tenant_id,
                entity_types=valid_types,
                property_names={
                    str(name)
                    for item in entities_in
                    if isinstance(item, dict) and isinstance(item.get("properties"), dict)
                    for name in item["properties"]
                },
            )
            hint_sources: list[HintSource] = []
            hints: list[dict] = []
            dated_entities: list[Entity] = []
            dated_names: set[str] = set()

            def _envelope():
                mw = uuid.uuid4()
                # review_status=accepted (not manual_asserted): these are
                # agent-researched facts committed as accepted, and the network
                # graph projection only draws relationships whose review_status
                # is 'accepted' -- manual_asserted edges are excluded, so they'd
                # render as loose nodes with no edges.
                return start_projection_run(
                    session,
                    tenant_id=tenant_id,
                    project_id=self._project_id,
                    source_asset_kind=AssetKind.ENTITY,
                    source_asset_id=mw,
                    trigger_kind="agent_materialize",
                    projector_id=GRAPH_FACT_MANUAL_PROJECTOR_ID,
                    write_scope=f"{GRAPH_FACT_MANUAL_PROJECTOR_ID}:entity:{mw}",
                    actor_id=self._user_id,
                    review_status=REVIEW_STATUS_ACCEPTED,
                    metadata={"tool": "materialize_ontology_records"},
                    stage_statuses=GRAPH_FACT_REVIEW_STAGE_STATUSES,
                )

            def _resolve(etype: str, name: str) -> uuid.UUID | None:
                key = (etype.strip().lower(), name.strip().lower())
                if key in by_key:
                    return by_key[key]
                # Exact (case-insensitive) name match -- not ``ilike``, so a
                # name containing % or _ can't wildcard-match a different entity.
                existing = session.scalar(
                    select(Entity)
                    .where(Entity.project_id == self._project_id)
                    .where(col(Entity.entity_type) == etype.strip().lower())
                    .where(func.lower(col(Entity.canonical_name)) == name.strip().lower())
                    .where(col(Entity.archived_at).is_(None))
                )
                if existing is not None:
                    by_key[key] = existing.id
                    return existing.id
                return None

            for item in entities_in:
                try:
                    etype = str(item.get("type") or "").strip().lower()
                    name = str(item.get("name") or "").strip()
                    if not etype or not name:
                        errors.append("entity missing type or name")
                        continue
                    if etype not in valid_types:
                        errors.append(f"unknown entity type {etype!r}")
                        continue
                    existing_id = _resolve(etype, name)
                    if existing_id is not None:
                        created.append(
                            {
                                "name": name,
                                "type": etype,
                                "entity_id": str(existing_id),
                                "reused": True,
                            }
                        )
                        continue
                    properties = item.get("properties") or {}
                    split = prepare_property_write(
                        properties,
                        schemas.get(etype),
                        context=WriteContext(
                            entity_type=etype,
                            project_id=self._project_id,
                            agent_observation_tool="correct_ontology_records.time_series_observations",
                        ),
                    )
                    # A record with dated values gets a savepoint, so a value
                    # refused after the create rolls back that record alone.
                    with session.begin_nested() if split.dated else nullcontext():
                        run, env = _envelope()
                        entity = create_entity(
                            session,
                            self._project_id,
                            etype,
                            name,
                            properties=split.flat,
                            context="Materialized from agent research.",
                            projection_envelope=env,
                            actor_id=self._user_id,
                        )
                        observations = write_dated_values(
                            session,
                            entity=entity,
                            split=split,
                            actor_id=self._user_id,
                            surface="materialize_ontology_records",
                            refresh=False,
                        )
                        complete_projection_run(
                            session, run, metadata={"entity_id": str(entity.id)}
                        )
                    if split.dated:
                        dated_entities.append(entity)
                        dated_names.update(split.dated)
                    by_key[(etype, name.lower())] = entity.id
                    hint_sources.append(HintSource(entity.id, entity.canonical_name, properties))
                    created.append(
                        {
                            "name": name,
                            "type": etype,
                            "entity_id": str(entity.id),
                            "reused": False,
                            "dated_values": len(observations),
                        }
                    )
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"entity {item.get('name')!r}: {exc}")

            rels_created = 0
            for rel in rels_in:
                try:
                    fid = _resolve(str(rel.get("from_type") or ""), str(rel.get("from_name") or ""))
                    tid = _resolve(str(rel.get("to_type") or ""), str(rel.get("to_name") or ""))
                    rtype = str(rel.get("type") or "").strip()
                    if fid is None or tid is None or not rtype:
                        errors.append(
                            f"relationship {rel.get('from_name')}->{rel.get('to_name')}: "
                            "unresolved endpoint or missing type"
                        )
                        continue
                    run, env = _envelope()
                    valid_from = parse_valid_time_cell(
                        rel.get("valid_from"), edge="from", label="valid_from"
                    )
                    valid_to = parse_valid_time_cell(
                        rel.get("valid_to"), edge="to", label="valid_to"
                    )
                    if valid_from is not None and valid_to is not None and valid_from > valid_to:
                        raise ValueError("valid_from must be at or before valid_to")
                    create_relationship(
                        session,
                        self._project_id,
                        fid,
                        tid,
                        rtype,
                        properties=rel.get("properties") or {},
                        projection_envelope=env,
                        valid_from=valid_from,
                        valid_to=valid_to,
                        distinct_valid_from=bool(rel.get("distinct_valid_from", False)),
                    )
                    complete_projection_run(session, run, metadata={})
                    rels_created += 1
                except Exception as exc:  # noqa: BLE001
                    label = f"{rel.get('from_name')}->{rel.get('to_name')}"
                    errors.append(f"relationship {label}: {exc}")

            new_count = sum(1 for c in created if not c.get("reused"))
            refresh_after_dated_writes(session, dated_entities, property_names=dated_names)
            hints += relationship_hints(
                session,
                project_id=self._project_id,
                tenant_id=tenant_id,
                sources=hint_sources,
                operation="agent",
                relationship_tool="the relationships list of this tool",
            )
            hints = _hints_the_agent_may_see(session, self._project_id, hints)

            # Record provenance for the assertion itself -- every entity the
            # agent resolved this run (newly created OR reused), as an
            # agent_action edge conversation -> entity. New entities already
            # carry projection lineage; reused ones do not, so without this a
            # legitimate materialize that only reuses existing entities (e.g.
            # attaching an already-created campaign) reports zero provenance and
            # the loop's mutation gate wrongly rejects it as "missing
            # provenance" -- then tells the agent to cite source_refs this tool
            # has no parameter for. Counting the recorded edges makes the gate
            # pass whenever anything actually resolved, honestly (the edge is
            # real lineage), and mirrors propose_ontology_operation.
            action_edges = 0
            # One guard around the whole loop, not per entry: a record_edge
            # failure poisons the Postgres transaction, so every later
            # iteration (and the final commit) would fail anyway -- per-entry
            # granularity buys no partial success, only duplicate error noise.
            try:
                for entry in created:
                    if record_agent_action(
                        session,
                        context=self._invocation_context,
                        target_kind=AssetKind.ENTITY,
                        target_id=uuid.UUID(entry["entity_id"]),
                        action="materialize_ontology_records",
                        tenant_id=tenant_id,
                        user_id=self._user_id,
                        extra={"reused": bool(entry.get("reused"))},
                    ):
                        action_edges += 1
            except Exception as exc:  # noqa: BLE001 - provenance is best-effort
                errors.append(f"provenance recording failed: {exc}")
            # Fall back to projection-lineage-backed new writes when no
            # agent_action edge could be recorded (context-less runs): those
            # entities are still auditable via their projection run.
            provenance_records = (action_edges or new_count) + rels_created

            # Make the writes render as a connected graph, not loose nodes:
            # baseline revision + projection recompute, without failing the
            # write on refresh problems.
            if new_count + rels_created > 0:
                from backend.modules.asset_graph.assets.network_graph_projection import (
                    refresh_network_projection_after_write,
                )

                refresh_error = refresh_network_projection_after_write(
                    session,
                    project_id=self._project_id,
                    source="materialize_ontology_records",
                )
                if refresh_error is not None:
                    errors.append(refresh_error)

            session.commit()

        # Nothing resolved at all (no entity created or reused, no relationship
        # written): the call wholly failed -- surface the real reason (e.g.
        # "unknown entity type 'email_campaign'") as an error so the agent sees
        # it, instead of letting a zero-provenance success be rejected by the
        # loop gate behind a misleading "missing provenance" message.
        if not created and rels_created == 0:
            return {
                "ok": False,
                "error": (
                    "materialize wrote nothing: "
                    + ("; ".join(errors) if errors else "no valid records provided")
                ),
            }

        result = {
            "ok": True,
            "entities": created,
            "entities_created": new_count,
            "entities_reused": len(created) - new_count,
            "relationships_created": rels_created,
            "errors": errors,
            "hints": hints,
        }
        return provenance_marker(result, records=provenance_records)


def _hints_the_agent_may_see(session, project_id: uuid.UUID, hints: list[dict]) -> list[dict]:
    """Drop a hint that names any record the agent may not see or use."""
    from backend.modules.assets import AssetKind
    from backend.modules.permissions.data_access.record_admission import hidden_ids

    named = {uuid.UUID(match["entity_id"]) for hint in hints for match in hint["matches"]}
    hidden = hidden_ids(session, project_id, AssetKind.ENTITY, named, "agent")
    return [
        hint
        for hint in hints
        if not any(uuid.UUID(match["entity_id"]) in hidden for match in hint["matches"])
    ]


def _count_by_type(records: list) -> str:
    """ "person x12, team x3" -- the breakdown a wrong-type batch shows up in."""
    counts: dict[str, int] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        kind = str(record.get("type") or "(untyped)")
        counts[kind] = counts.get(kind, 0) + 1
    ordered = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    return ", ".join(f"{kind} x{count}" for kind, count in ordered[:10])


def _sample_names(records: list, *, limit: int = 5) -> str:
    """A few real names, so a malformed batch is obvious at a glance."""
    names = []
    for record in records[:limit]:
        if not isinstance(record, dict):
            continue
        name = record.get("name") or record.get("display_name") or record.get("id")
        if name:
            names.append(str(name))
    if not names:
        return ""
    suffix = f", ... {len(records)} total" if len(records) > len(names) else ""
    return ", ".join(names) + suffix
