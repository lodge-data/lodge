"""LLM-powered raw ontology observation extraction from document chunks.

Extraction is deliberately open-world: the prompt does not receive the
project's ontology registry. Backend resolver services map raw type, field,
and predicate surfaces onto governed vocabulary after extraction.
"""

import json
import logging

from openai import AsyncOpenAI

from backend.core.ontology.extraction.parsing import extract_json_text
from backend.models.knowledge.entities import OntologySchema

logger = logging.getLogger(__name__)


def _build_extraction_prompt(
    chunk_text: str,
    schema: OntologySchema | None,
    document_title: str = "",
) -> str:
    """Build an extraction prompt without embedding ontology vocabulary.

    ``schema`` is accepted for backwards-compatible callers but intentionally
    unused. Web-scale crawls must not stuff even a compact ontology into the
    prompt; canonicalization belongs in the retrieval-governed resolver.
    """
    _ = schema

    return f"""Extract source-grounded entity and relationship observations from this text.

Document: {document_title}
Text:
{chunk_text}

Rules:
1. Only extract entities with enough info (full names for people, specific names for orgs)
2. Include a brief context quote showing where each entity is mentioned
3. For relationships, only include ones explicitly stated or strongly implied
4. Be conservative -- only extract what's clearly there
5. IMPORTANT: Fill in raw structured attributes exactly as the source labels them
6. Do not combine multiple legal entities into one entity. If text says "A and B",
   emit A and B separately when each side is a real entity.
7. Collective litigation labels like "Bosch Defendants" may be emitted only as their
   own explicitly named collective label. Do not add member company names as aliases
   of the collective, and do not add the collective label as an alias of a member.
8. Never use another party's name as an alias unless the text explicitly says it is
   an alias, DBA, former name, or legal successor. Regulators, courts, plaintiffs,
   defendants, and counterparties are not aliases of one another.
9. If a phrase names a party group with "and" or commas, prefer separate entities
   plus relationships/evidence over a single organization named with the whole phrase.
10. Do not invent canonical ontology types, fields, or relationship names.
    Use the source's own labels and natural descriptions. Lodge resolves them
    against the ontology registry after extraction.

Return a JSON object:
{{
  "entities": [
    {{
      "name": "string",
      "type": "string (raw source/natural type, not a governed registry choice)",
      "properties": {{
        "raw_source_label": "value copied or normalized from the source",
        "...": "include ALL relevant raw structured fields"
      }},
      "context": "string (brief quote, max 200 chars)"
    }}
  ],
  "relationships": [
    {{
      "from_name": "string",
      "from_type": "string",
      "to_name": "string",
      "to_type": "string",
      "relationship": "string (raw predicate stated or implied by the source)",
      "context": "string (brief quote)"
    }}
  ]
}}"""


async def extract_entities_from_chunk(
    client: AsyncOpenAI,
    model: str,
    chunk_text: str,
    schema: OntologySchema | None = None,
    document_title: str = "",
    provider: str = "openai",
) -> dict:
    """Extract entities and relationships from a single chunk.

    Returns {"entities": [...], "relationships": [...]}.
    """
    prompt = _build_extraction_prompt(chunk_text, schema, document_title)

    try:
        response = await client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are an entity extraction system. "
                        "Return ONLY a JSON object, nothing else. "
                        "Do not use <think> tags. Do not explain."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=2000,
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

        raw_text = response.choices[0].message.content or "{}"
        text = extract_json_text(raw_text)
        result = json.loads(text)
        entities = result.get("entities", [])
        relationships = result.get("relationships", [])

        logger.debug(
            "Extracted %d entities, %d relationships from chunk",
            len(entities),
            len(relationships),
        )
        return {"entities": entities, "relationships": relationships}

    except json.JSONDecodeError as exc:
        logger.warning("Failed to parse extraction JSON: %s", exc)
        return {"entities": [], "relationships": []}
    except Exception as exc:
        logger.warning("Entity extraction failed: %s", exc)
        return {"entities": [], "relationships": []}
