"""
Entity resolution against the growing registry.

For each extracted entity, finds candidates in the registry using
trigram similarity, then uses the LLM to confirm or deny matches
with full context from both the new mention and the registry.
"""

import json
import logging
import uuid

from openai import AsyncOpenAI
from sqlmodel import Session, col, select, text

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql
from backend.core.ontology.extraction.parsing import extract_json_text
from backend.core.security.sql_safety import escape_ilike
from backend.models.knowledge.entities import Entity

_CURRENT_BRANCH_OWNED = branch_owned_sql(None, param="current_project_branch_id", table="entities")

logger = logging.getLogger(__name__)


async def find_candidates(
    session: Session,
    project_id: uuid.UUID,
    entity_name: str,
    entity_type: str,
    limit: int = 10,
    comparable_types: frozenset[str] | None = None,
) -> list[Entity]:
    """Find candidate entities from the registry using fuzzy matching.

    ``comparable_types`` (the scoped type's rigid family) widens the search to
    every in-family type, so a differently-typed same-real-world entity can be a
    candidate. Without it the search stays scoped to the exact type.
    """
    entity_types = sorted(comparable_types) if comparable_types else [entity_type]
    try:
        # Try trigram similarity (requires pg_trgm extension)
        results = session.execute(
            text(
                f"""
                SELECT id FROM entities
                WHERE project_id = :project_id
                AND entity_type = ANY(CAST(:entity_types AS text[]))
                AND ({main_owned_sql(None, table="entities")}
                     OR {_CURRENT_BRANCH_OWNED})
                AND (
                    similarity(canonical_name, :name) > 0.2
                    OR canonical_name ILIKE :pattern
                    OR EXISTS (
                        SELECT 1 FROM unnest(aliases) AS alias
                        WHERE similarity(alias, :name) > 0.2
                        OR alias ILIKE :pattern
                    )
                )
                ORDER BY similarity(canonical_name, :name) DESC
                LIMIT :limit
                """
            ),
            {
                "project_id": str(project_id),
                "entity_types": entity_types,
                "name": entity_name,
                "pattern": f"%{entity_name}%",
                "limit": limit,
                "current_project_branch_id": current_project_branch_id(),
            },
        )
        ids = [row[0] for row in results.all()]
        if ids:
            return list(session.exec(select(Entity).where(col(Entity.id).in_(ids))).all())
    except Exception:
        logger.debug("pg_trgm query failed, falling back to ILIKE")

    # Fallback: simple ILIKE (escape wildcards in entity name)
    safe_name = escape_ilike(entity_name)
    return list(
        session.exec(
            select(Entity)
            .where(
                Entity.project_id == project_id,
                col(Entity.entity_type).in_(entity_types),
                col(Entity.canonical_name).ilike(f"%{safe_name}%"),
                branch_scope_clause(Entity),
            )
            .limit(limit)
        ).all()
    )


async def resolve_entity(
    client: AsyncOpenAI,
    model: str,
    extracted: dict,
    candidates: list[Entity],
    chunk_context: str,
    provider: str = "openai",
) -> Entity | None:
    """Determine if an extracted entity matches a candidate.

    Uses fast string matching first, falls back to LLM for ambiguous cases.
    Returns the matching Entity, or None if this is a new entity.
    """
    if not candidates:
        return None

    name = extracted.get("name", "").strip().lower()

    # Fast path: exact name match (case-insensitive)
    for c in candidates:
        if c.canonical_name.lower() == name:
            logger.info("Exact match: '%s' -> '%s'", extracted["name"], c.canonical_name)
            return c
        if name in [a.lower() for a in c.aliases]:
            logger.info("Alias match: '%s' -> '%s'", extracted["name"], c.canonical_name)
            return c

    candidates_text = "\n".join(
        f"- ID:{c.id} | {c.canonical_name} ({c.entity_type}): "
        f"{c.context_summary}. "
        f"Aliases: {', '.join(c.aliases[:5])}. "
        f"Props: {json.dumps(c.properties)}. "
        f"Seen {c.mention_count}x."
        for c in candidates
    )

    prompt = (
        "You are resolving entity mentions across documents.\n\n"
        f'New mention: "{extracted["name"]}" (type: {extracted["type"]})\n'
        f"Properties: {json.dumps(extracted.get('properties', {}))}\n"
        f"Context: {chunk_context}\n\n"
        f"Existing entities that might match:\n{candidates_text}\n\n"
        "Is this the SAME entity as any candidate? Consider name variations, "
        "context clues, and property alignment.\n\n"
        'Return JSON: {"match": "ID or NEW", "confidence": 0.0-1.0, "reasoning": "brief"}'
    )

    try:
        response = await client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Resolve entity mentions. Return ONLY a JSON object, nothing else. "
                        "Do not use <think> tags. Do not explain. Just the JSON."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=500,
            temperature=0.1,
        )

        if response.usage is not None:
            from backend.core.ops.token_usage import record_usage_background
            from backend.core.ops.usage_introspection import extract_usage_details

            usage = extract_usage_details(response.usage)
            record_usage_background(
                provider=provider,
                model_id=model,
                input_tokens=usage.prompt_tokens,
                output_tokens=usage.completion_tokens,
                cached_input_tokens=usage.cached_tokens,
                already_accounted=usage.accounted,
            )

        raw_resp = response.choices[0].message.content or "{}"
        text_resp = extract_json_text(raw_resp)
        result = json.loads(text_resp)
        match_id = result.get("match", "NEW")
        confidence = result.get("confidence", 0.0)

        if match_id == "NEW" or confidence < 0.5:
            return None

        for c in candidates:
            if str(c.id) == match_id:
                logger.info(
                    "Resolved '%s' -> '%s' (%.2f): %s",
                    extracted["name"],
                    c.canonical_name,
                    confidence,
                    result.get("reasoning", ""),
                )
                return c

        return None

    except Exception as exc:
        logger.warning("Entity resolution failed: %s", exc)
        return None
