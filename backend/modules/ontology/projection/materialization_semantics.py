"""Server-owned mapping semantics required to reuse completed outputs."""

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import ROW_RELATIONSHIP_AGGREGATIONS

# v4: single-valued relationship types keep only the latest source row's target
# per entity and interval, so a multi-row mapping's v3 outputs may hold
# superseded edges. A one-row-per-entity mapping never has competing rows, so
# its v3 outputs are identical under v4 and stay current: the bump rebuilds
# only the mappings whose output can differ.
RELATIONSHIP_IDENTITY_CONTRACT = "exact_contributions_snapshot_types_v4"
_SINGLE_ROW_EQUIVALENT_CONTRACT = "exact_contributions_snapshot_types_v3"
RELATIONSHIP_IDENTITY_OPTION = "relationship_identity_contract"
#: Hash of the mapping configuration a run materialized. It proves a prior
#: output still matches the mapping when only ``updated_at`` moved (a merge,
#: a rename, a status or approval change).
MAPPING_CONTENT_FINGERPRINT_OPTION = "mapping_content_fingerprint"


def mapping_content_fingerprint(mapping: TabularOntologyMapping) -> str:
    """Hash of everything in the mapping that shapes materialized output.

    Identity (id, datatable) and the source schema are compared separately.
    """
    return hashlib.sha256(
        json.dumps(mapping.mapping_config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def stamp_relationship_semantics(
    options: Mapping[str, Any] | None, mapping: TabularOntologyMapping
) -> dict[str, Any]:
    """Replace caller-supplied stamps; entity-only mappings need no repair."""
    result = dict(options or {})
    if (mapping.mapping_config or {}).get("relationship_mappings"):
        result[RELATIONSHIP_IDENTITY_OPTION] = RELATIONSHIP_IDENTITY_CONTRACT
    else:
        result.pop(RELATIONSHIP_IDENTITY_OPTION, None)
    result[MAPPING_CONTENT_FINGERPRINT_OPTION] = mapping_content_fingerprint(mapping)
    return result


def relationship_semantics_current(
    options: Mapping[str, Any] | None, mapping: TabularOntologyMapping
) -> bool:
    config = mapping.mapping_config or {}
    if not config.get("relationship_mappings"):
        return True
    stamped = (options or {}).get(RELATIONSHIP_IDENTITY_OPTION)
    if stamped == RELATIONSHIP_IDENTITY_CONTRACT:
        return True
    return (
        stamped == _SINGLE_ROW_EQUIVALENT_CONTRACT
        and config.get("aggregation") not in ROW_RELATIONSHIP_AGGREGATIONS
    )


def output_inputs_changed(previous: Mapping[str, Any] | None, current: Mapping[str, Any]) -> bool:
    """Whether restamped options change a run's output inputs.

    The first content fingerprint on a run queued before fingerprints existed
    is not a change.
    """
    before = dict(previous or {})
    recorded = before.pop(MAPPING_CONTENT_FINGERPRINT_OPTION, None)
    after = dict(current)
    stamped = after.pop(MAPPING_CONTENT_FINGERPRINT_OPTION, None)
    return before != after or (recorded is not None and recorded != stamped)
