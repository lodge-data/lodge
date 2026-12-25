"""
Agentic entity resolution with semantic search.

The corpus batch-processing implementation lives in ``corpus`` so oversized
agent code stays easier to review and verify; this module keeps the
compatibility exports older imports rely on.
"""

from backend.core.ontology.agents.corpus import (
    BATCH_SIZE as BATCH_SIZE,
)
from backend.core.ontology.agents.corpus import (
    ENTITY_COLLECTION as ENTITY_COLLECTION,
)
from backend.core.ontology.agents.corpus import (
    _candidate_trace as _candidate_trace,
)
from backend.core.ontology.agents.corpus import (
    _comparable_types_or_none as _comparable_types_or_none,
)
from backend.core.ontology.agents.corpus import (
    _direct_live_entity_candidates as _direct_live_entity_candidates,
)
from backend.core.ontology.agents.corpus import (
    _embed_entity as _embed_entity,
)
from backend.core.ontology.agents.corpus import (
    _filter_live_entity_candidates as _filter_live_entity_candidates,
)
from backend.core.ontology.agents.corpus import (
    _merge_candidate_lists as _merge_candidate_lists,
)
from backend.core.ontology.agents.corpus import (
    _normalize_entity_name as _normalize_entity_name,
)
from backend.core.ontology.agents.corpus import (
    _search_entity_candidates as _search_entity_candidates,
)
from backend.core.ontology.agents.corpus import (
    process_corpus_semantic as process_corpus_semantic,
)
