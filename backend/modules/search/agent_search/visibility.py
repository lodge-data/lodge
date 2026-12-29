"""Governed discovery and text for search candidates, neighbors and locators.

Search reads on the person's governed connection, so row-level security already
leaves out records and assets the person cannot read. A search result is put
in front of an agent, which is the ``agent`` operation: a key the operation
withholds is dropped, and an entity keeps only the fields the agent may
disclose.
"""

import json
from dataclasses import replace

from backend.core.agent.agent_disclosure import (
    agent_entity_views,
    agent_hidden_ids,
    agent_withheld_fields,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_visibility import entities_by_id, entity_visibility

_PROJECT_TOOLS = frozenset({AssetKind.ONTOLOGY_STUDIO.value, AssetKind.MODEL_STUDIO.value})


def visible_keys(session, project, caller, authz, keys):
    """The keys the agent may use, checked in one batch per asset kind."""
    capabilities = authz.capabilities
    keys = {
        key
        for key in keys
        if (
            "ontology.data.read" in capabilities
            if key[0] == "entity"
            else {"asset.read.metadata", "asset.read.content"} <= capabilities
        )
    }
    # The Data Map and Model Studio are project tools with no record to admit.
    keys = {key for key in keys if key[0] not in _PROJECT_TOOLS}
    for kind in {key[0] for key in keys}:
        ids = [key[1] for key in keys if key[0] == kind]
        asset_kind = AssetKind(kind)
        denied = agent_hidden_ids(session, project.id, asset_kind, ids)
        if asset_kind != AssetKind.ENTITY:
            # Opaque indexed content has no field-aware renderer, so a field
            # the agent may not disclose withholds the whole asset.
            denied.update(agent_withheld_fields(session, project.id, asset_kind, ids))
        keys = {key for key in keys if key[0] != kind or key[1] not in denied}
    ids = [key[1] for key in keys if key[0] == "entity"]
    if ids:
        rows = entity_visibility(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=ids,
            operation="agent",
        ).projection_rows()
        live_ids = {row.entity_id for row in rows}
        keys = {key for key in keys if key[0] != "entity" or key[1] in live_ids}
    return keys


def govern_entity_documents(session, project_id, documents):
    """Replace each entity document's text with what the agent may disclose."""
    ids = [key[1] for key in documents if key[0] == "entity"]
    views = agent_entity_views(session, project_id, entities_by_id(session, ids))
    for entity_id in ids:
        key = ("entity", entity_id)
        view = views.get(entity_id)
        if view is None:
            documents.pop(key, None)
            continue
        name = str(view["canonical_name"] or "")
        fields = {
            "name": name,
            "description": str(view["context_summary"] or ""),
            "aliases": " ".join(view["aliases"]),
            "properties": json.dumps(view["properties"], ensure_ascii=False, default=str),
        }
        documents[key] = replace(
            documents[key],
            name=name,
            description=fields["description"],
            fields=fields,
            locator_hints={},
        )
    return documents
