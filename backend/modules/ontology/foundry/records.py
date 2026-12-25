"""Entity-record extraction contract: schema, prompt, and validation.

One extraction call per document produces consolidated entity records —
within-document coreference is the extractor's job, so "Dr. Mark",
"mark", "Dr. M", and "the deponent" arrive as ONE record carrying the
full alias set. Mention contexts are the contrastive training signal for
the blocking encoder; relation assertions feed predicate resolution.

The schema is versioned: any change to the prompt or the response schema
must bump ``ENTITY_RECORD_PROMPT_VERSION`` so dataset snapshots stay
comparable across extraction generations.

This module is a re-export shim: the schema lives in ``records_schema``,
the prompt text in ``records_prompts``, and response parsing in
``records_parsing``. Import from any of the three; all are re-exported here
for backward compatibility.
"""

from __future__ import annotations

from backend.modules.ontology.foundry.records_parsing import (
    ExtractionOutputTruncatedError,
    parse_extraction_response,
)
from backend.modules.ontology.foundry.records_prompts import (
    entity_record_system_prompt,
    format_extraction_user_message,
    format_source_header,
)
from backend.modules.ontology.foundry.records_schema import (
    _RESPONSE_ONLY_FIELDS,
    ENTITY_RECORD_PROMPT_VERSION,
    DocumentExtraction,
    EntityRecord,
    RecordMention,
    RecordRelation,
    SameAsClaim,
    entity_record_response_schema,
)

__all__ = [
    "_RESPONSE_ONLY_FIELDS",
    "ENTITY_RECORD_PROMPT_VERSION",
    "DocumentExtraction",
    "EntityRecord",
    "SameAsClaim",
    "ExtractionOutputTruncatedError",
    "RecordMention",
    "RecordRelation",
    "entity_record_response_schema",
    "entity_record_system_prompt",
    "format_extraction_user_message",
    "format_source_header",
    "parse_extraction_response",
]
