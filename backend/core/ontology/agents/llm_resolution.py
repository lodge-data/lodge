"""LLM-backed entity candidate resolution for ontology extraction agents."""

from __future__ import annotations

import json
import logging

from openai import AsyncOpenAI

from backend.core.ontology.extraction.parsing import extract_json_text

logger = logging.getLogger(__name__)


async def resolve_with_candidates(
    client: AsyncOpenAI,
    model: str,
    extracted: dict,
    candidates: list[dict],
    chunk_context: str,
    provider: str = "openai",
) -> str | None:
    """Return the matched entity id, or ``None`` when candidates are not the same entity."""
    if not candidates:
        return None

    good_candidates = [candidate for candidate in candidates if candidate["score"] > 0.3]
    if not good_candidates:
        return None

    cand_text = "\n".join(
        f"- ID:{candidate['entity_id']} (score:{candidate['score']:.2f}): {candidate['content']}"
        for candidate in good_candidates
    )

    prompt = (
        f'Entity mention: "{extracted["name"]}" ({extracted.get("type", "?")})\n'
        f"Properties: {json.dumps(extracted.get('properties', {}))}\n"
        f"Context: {chunk_context}\n\n"
        f"Top registry matches:\n{cand_text}\n\n"
        "Is this the SAME entity as any match above? "
        "Consider name variations, context clues, properties.\n\n"
        'Return JSON only: {"match_id": "ID or null", "confidence": 0.0-1.0}'
    )

    try:
        response = await client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": "Entity resolver. Return ONLY JSON. No think tags.",
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=150,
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

        raw = response.choices[0].message.content or "{}"
        cleaned = extract_json_text(raw)
        result = json.loads(cleaned)
        match_id = result.get("match_id")
        confidence = result.get("confidence", 0.0)

        if match_id and match_id != "null" and confidence >= 0.6:
            return str(match_id)
        return None

    except Exception as exc:
        logger.debug("Resolution LLM call failed: %s", exc)
        return None
