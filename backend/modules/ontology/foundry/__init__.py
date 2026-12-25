"""Training-data foundry for the ontology learned-resolution program.

The foundry owns the entity-record extraction contract (the schema every
extraction provider produces), turns extraction outputs into training data
(within-document coreference pairs), and writes versioned dataset snapshots.
See docs/architecture/ontology-learned-resolution-program.md section 6.
"""

from backend.modules.ontology.foundry.records import (
    ENTITY_RECORD_PROMPT_VERSION,
    DocumentExtraction,
    EntityRecord,
    RecordMention,
    RecordRelation,
    SameAsClaim,
    entity_record_response_schema,
    entity_record_system_prompt,
)

__all__ = [
    "ENTITY_RECORD_PROMPT_VERSION",
    "DocumentExtraction",
    "EntityRecord",
    "SameAsClaim",
    "RecordMention",
    "RecordRelation",
    "entity_record_response_schema",
    "entity_record_system_prompt",
]
