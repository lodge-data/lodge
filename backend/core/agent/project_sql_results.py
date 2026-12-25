"""Result citations and limits for project SQL."""

from typing import Any

from backend.core.agent._source_refs import MAX_SOURCE_REFS_PER_RESULT, ref_key, source_ref
from backend.core.agent.project_sql_relations import ENTITY_RELATIONS
from backend.modules.assets import AssetKind

# Which ontology_* columns name an asset, derived from the relation schemas so
# the two cannot drift. The kind has to match the id or the citation dangles: an
# operation run id cited as an entity resolves to nothing.
_CITEABLE_ID_COLUMNS: dict[str, AssetKind] = {
    column["name"]: column["cites"]
    for spec in ENTITY_RELATIONS.values()
    for column in spec["columns"]
    if column.get("cites")
}

# Told to the agent when an ontology read is honestly uncitable, so it knows the
# result stands and how to make the next one citeable.
_COARSE_ONTOLOGY_READ_NOTE = (
    "These rows carry no id column, so there is no asset to cite. Select an id "
    "alongside the aggregate (" + ", ".join(_CITEABLE_ID_COLUMNS) + ") if a "
    "downstream artifact needs to cite these findings."
)


def _projection_payload(projection: Any) -> dict[str, Any]:
    return {
        "projection_id": str(projection.id),
        "project_id": str(projection.project_id),
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        "node_count": projection.node_count,
        "edge_count": projection.edge_count,
        "community_count": projection.community_count,
    }


def _source_refs_from_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cite the distinct governed assets appearing in ontology_* result rows.

    Capped at ``MAX_SOURCE_REFS_PER_RESULT`` so a large read stays a bounded set
    of citations. A pure aggregate that selects no id column yields no refs --
    the read is coarse and there is nothing specific to cite, which
    ``uncitable_reason`` declares rather than papering over with a made-up ref.
    """
    seen: set[tuple[str, str, str]] = set()
    refs: list[dict[str, Any]] = []
    for row in rows:
        for column, kind in _CITEABLE_ID_COLUMNS.items():
            value = row.get(column)
            if not value:
                continue
            ref = source_ref(kind=kind, asset_id=str(value), locator=None, edge_type="cites")
            key = ref_key(ref)
            if key in seen:
                continue
            seen.add(key)
            refs.append(ref)
            if len(refs) >= MAX_SOURCE_REFS_PER_RESULT:
                return refs
    return refs


def _scope(raw: object) -> str:
    value = str(raw or "all").strip()
    return value if value in {"all", "tables", "graph"} else "all"


def _row_cap(raw: object, default: int, maximum: int) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= maximum:
        raise ValueError(f"max_rows must be an integer between 1 and {maximum}")
    return raw
