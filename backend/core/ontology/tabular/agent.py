"""Ontology agent that treats DataTable rows as source chunks."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from typing import Any

from openai import AsyncOpenAI

from backend.core.agent.contracts import Tool
from backend.core.agent.loop import AgentLoop
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.ontology.agents.semantic import ENTITY_COLLECTION, _embed_entity
from backend.core.ontology.resolution.tools import GetEntityProfileTool, SearchRegistryTool
from backend.core.ontology.tabular.commit import CommitTabularEntityTool
from backend.core.vectors.base import VectorStore
from backend.models.knowledge.entities import DEFAULT_ENTITY_TYPES, OntologySchema
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.modules.asset_graph.runtime.deadline import (
    GraphExecutionCancelled,
    GraphExecutionDeadlineExceeded,
)
from backend.modules.ontology.project_ontology.extension import effective_ontology_schema

logger = logging.getLogger(__name__)

BATCH_SIZE = 10


def _property_names(properties: object) -> list[str]:
    if not isinstance(properties, list):
        return []
    names: list[str] = []
    for prop in properties:
        if isinstance(prop, str):
            names.append(prop)
        elif isinstance(prop, dict) and isinstance(prop.get("name"), str):
            names.append(prop["name"])
    return names


async def resolve_tabular_rows(
    client: AsyncOpenAI,
    model: str,
    embedder: EmbeddingProvider,
    vectors: VectorStore,
    session_factory,
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    rows: list[dict[str, Any]],
    tenant_id: uuid.UUID | None = None,
    base_url: str | None = None,
    on_progress=None,
    provider: str = "openai",
    client_type: str = "openai_compat",
    supports_reasoning: bool = False,
    execution: Any = None,
    resume_context: str | None = None,
    parent_projection_run_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Run the ontology agent over DataTable rows."""

    from sqlmodel import select

    from backend.core.ops.checkpoint import (
        checkpoint,
        complete_run,
        get_or_create_run,
        get_resume_index,
        log_error,
        update_metrics,
        update_progress,
    )
    from backend.core.ops.spend_gate import make_spend_gate
    from backend.core.ops.token_usage import record_usage_background
    from backend.models.knowledge.entities import Entity

    if execution:
        execution.check()
    await vectors.ensure_collection(ENTITY_COLLECTION, embedder.dimension())
    with session_factory() as session:
        schema = effective_ontology_schema(session, project_id=project_id)
        system_prompt = _build_tabular_resolution_prompt(schema)
        digest = hashlib.sha256()
        for value in [
            project_id,
            datatable_id,
            tenant_id,
            model,
            provider,
            system_prompt,
            base_url,
            client_type,
            supports_reasoning,
            resume_context,
        ]:
            digest.update(json.dumps(str(value)).encode())
        for row in rows:
            digest.update(json.dumps(row, sort_keys=True, default=str).encode())
        run = get_or_create_run(
            session,
            project_id,
            "tabular_entity_extraction",
            total_items=len(rows),
            resume_key=f"tabular-snapshot-v1:{digest.hexdigest()}",
        )
        run_id = run.id
        start_batch = get_resume_index(run)
        saved_totals = (run.last_checkpoint or {}).get("tabular_totals")
        if start_batch and (
            not isinstance(saved_totals, dict) or saved_totals.get("failed_batches")
        ):
            start_batch = 0

    totals: dict[str, Any] = {
        "created": 0,
        "merged": 0,
        "reused": 0,
        "needs_review": 0,
        "failed_batches": [],
        "entity_ids": [],
        "contribution_keys": [],
    }
    if start_batch and isinstance(saved_totals, dict):
        totals.update(saved_totals)

    for batch_idx in range(start_batch, len(rows), BATCH_SIZE):
        if execution:
            execution.check()
        batch = rows[batch_idx : batch_idx + BATCH_SIZE]
        row_locators = {
            str(row["row_key"]): dict(row["locator"])
            for row in batch
            if row.get("row_key") and row.get("locator")
        }
        batch_num = batch_idx // BATCH_SIZE + 1
        tools: list[Tool] = [
            SearchRegistryTool(
                embedder,
                vectors,
                project_id,
                session_factory=session_factory,
                tenant_id=tenant_id,
            ),
            GetEntityProfileTool(
                session_factory,
                project_id,
                generate_llm_summary=False,
            ),
            CommitTabularEntityTool(
                session_factory,
                project_id,
                datatable_id,
                tenant_id,
                row_locators=row_locators,
                run_id=run_id,
                execution=execution,
                parent_projection_run_id=parent_projection_run_id,
            ),
        ]
        batch_text = "\n\n".join(
            (
                f"--- Row {row.get('row_number', batch_idx + offset + 1)} "
                f"(row_key: {row['row_key']}) ---\n{row['content']}"
            )
            for offset, row in enumerate(batch)
        )
        messages = [
            {
                "role": "user",
                "content": (
                    f"Process table row batch {batch_num} "
                    f"(rows {batch_idx + 1}-{batch_idx + len(batch)}):\n"
                    f"{batch_text}\n\n"
                    "Extract entities from each row, search the registry, and commit "
                    "each entity with the exact row_key shown for its source row."
                ),
            }
        ]
        agent = AgentLoop(
            api_key=str(getattr(client, "api_key", None) or "unused"),
            model=model,
            tools=tools,
            system_prompt=system_prompt,
            base_url=base_url,
            provider=provider,
            client_type=client_type,
            supports_reasoning=supports_reasoning,
            # Unattended: no conversation stream, so no operator can
            # answer a prompt. Approval mode here would refuse every
            # write instead of blocking on a question nobody sees.
            permission_mode="auto",
            max_tokens=4096,
            # One fresh loop per row batch, unattended, across a whole
            # DataTable. The credentials were resolved once before the
            # first batch, so the entry gate saw a budget that may be
            # long gone by the last one.
            spend_gate=make_spend_gate(session_factory, tenant_id=tenant_id),
        )
        try:
            async for event in agent.run(messages):
                if execution:
                    execution.check()
                if event.type != "tool_result":
                    continue
                result = event.data.get("result", {})
                if event.data.get("is_error") or (isinstance(result, dict) and result.get("error")):
                    raise RuntimeError(f"Row-agent tool failed: {result}")
                if not isinstance(result, dict):
                    continue
                status = result.get("status")
                entity_id = result.get("entity_id")
                if entity_id:
                    entity_id_text = str(entity_id)
                    if entity_id_text not in totals["entity_ids"]:
                        totals["entity_ids"].append(entity_id_text)
                contribution_key = result.get("contribution_key")
                if contribution_key:
                    contribution_key_text = str(contribution_key)
                    if contribution_key_text not in totals["contribution_keys"]:
                        totals["contribution_keys"].append(contribution_key_text)
                if result.get("needs_review"):
                    totals["needs_review"] += 1
                if status == "created" and entity_id:
                    totals["created"] += 1
                    await _embed_after_commit(
                        session_factory,
                        embedder,
                        vectors,
                        uuid.UUID(str(entity_id)),
                        project_id,
                        tenant_id=tenant_id,
                    )
                elif status == "merged" and entity_id:
                    totals["merged"] += 1
                    await _embed_after_commit(
                        session_factory,
                        embedder,
                        vectors,
                        uuid.UUID(str(entity_id)),
                        project_id,
                        tenant_id=tenant_id,
                    )
                elif status == "reused" and entity_id:
                    totals["reused"] += 1
        except (GraphExecutionCancelled, GraphExecutionDeadlineExceeded):
            raise
        except Exception as exc:
            logger.warning("Tabular row batch %d failed, continuing: %s", batch_num, exc)
            totals["failed_batches"].append(
                {
                    "batch": batch_num,
                    "row_range": f"{batch_idx + 1}-{batch_idx + len(batch)}",
                    "error": str(exc),
                }
            )
            with session_factory() as session:
                run = session.get(PipelineRun, run_id)
                if run:
                    log_error(session, run, f"batch_{batch_num}", str(exc))

        record_usage_background(
            provider=provider,
            model_id=model,
            input_tokens=agent.unfunded_input_tokens,
            output_tokens=agent.unfunded_output_tokens,
            cached_input_tokens=agent.unfunded_cached_input_tokens,
        )
        with session_factory() as session:
            if execution:
                execution.guard(session)
            run = session.get(PipelineRun, run_id)
            if run:
                checkpoint(
                    session,
                    run,
                    min(batch_idx + len(batch), len(rows)),
                    extra={"tabular_totals": totals},
                )
                update_progress(
                    session,
                    run,
                    processed=min(batch_idx + len(batch), len(rows)),
                    failed=len(totals["failed_batches"]),
                )
                update_metrics(
                    session,
                    run,
                    {
                        "entities_created": totals["created"],
                        "entities_merged": totals["merged"],
                        "entities_reused": totals["reused"],
                        "failed_batches": len(totals["failed_batches"]),
                    },
                )
        if on_progress:
            on_progress(
                batch_idx + len(batch),
                len(rows),
                totals["created"] + totals["merged"] + totals["reused"],
            )

    with session_factory() as session:
        if execution:
            execution.guard(session)
        total_entities = len(
            session.exec(select(Entity.id).where(Entity.project_id == project_id)).all()
        )
        run = session.get(PipelineRun, run_id)
        if run:
            complete_run(session, run, "complete" if not totals["failed_batches"] else "partial")
            update_metrics(
                session,
                run,
                {
                    "total_entities": total_entities,
                    "entities_created": totals["created"],
                    "entities_merged": totals["merged"],
                    "entities_reused": totals["reused"],
                },
            )
    return {**totals, "total_entities": total_entities, "run_id": str(run_id)}


def _build_tabular_resolution_prompt(schema: OntologySchema | None) -> str:
    entity_types = (schema.entity_types if schema else None) or DEFAULT_ENTITY_TYPES
    type_desc = "\n".join(
        (
            f"- {item['name']} "
            f"(properties: {', '.join(_property_names(item.get('properties')) or ['none'])})"
        )
        for item in entity_types
    )
    return (
        "You are an ontology extraction agent treating table rows as source chunks.\n\n"
        f"## Entity Types\n{type_desc}\n\n"
        "## Process\n"
        "- Read every row in the batch.\n"
        "- Extract every person, organization, place, event, or other entity supported "
        "by the schema.\n"
        "- A single row may produce zero, one, or multiple entities.\n"
        "- Deduplicate aliases within the batch before committing.\n"
        "- Use search_registry for cross-row and prior-registry matches.\n"
        "- Commit every entity with commit_entity and the exact row_key shown above "
        "the row where the evidence came from.\n"
        "- Do not write relationships in this pass; relationship projection runs "
        "after entity resolution.\n"
        "- After committing all entities, respond with 'Done.'\n"
    )


async def _embed_after_commit(
    session_factory,
    embedder: EmbeddingProvider,
    vectors: VectorStore,
    entity_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> None:
    from backend.models.knowledge.entities import Entity
    from backend.modules.ontology.entity_profiles.service import ensure_entity_profile

    with session_factory() as session:
        entity = session.get(Entity, entity_id)
        if entity is None:
            return
        profile = ensure_entity_profile(
            session,
            entity,
            generate_llm_summary=False,
        )
        await _embed_entity(
            embedder,
            vectors,
            entity,
            project_id,
            tenant_id=tenant_id,
            profile=profile,
        )
        session.commit()


__all__ = [
    "CommitTabularEntityTool",
    "resolve_tabular_rows",
]
