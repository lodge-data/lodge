"""What a definition copy created, and which copied pipelines need the customer's AI."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from backend.config import settings


def pipeline_uses_customer_ai(nodes: Iterable[tuple[str, Mapping[str, Any] | None]]) -> bool:
    """Whether running a pipeline with these (node type, config) steps needs the customer's AI.

    ``agent_run`` calls the organization's chat model. Applying a mapping
    queues entity resolution, which embeds entities and may ask the LLM judge.
    Web enrichment through Exa needs the organization's own search key. Every
    other step runs Lodge code, the customer's function code or Lodge-hosted
    models (billed as compute).
    """
    for node_type, config in nodes:
        options = config or {}
        if node_type == "agent_run":
            return True
        # Only an explicit apply_mapping mode applies mappings; a step with no
        # mode is a plain table refresh, as ``is_apply_mapping_node`` decides.
        if node_type == "datatable_materialization" and options.get("mode") == "apply_mapping":
            return True
        if node_type == "web_enrich":
            # Normalized exactly as the enrichment runtime reads it, so " Exa" is Exa.
            provider = str(
                options.get("provider") or settings.web_search_default_provider or "ddgs"
            )
            if provider.strip().lower() == "exa":
                return True
    return False


@dataclass
class CopyReport:
    """What one copy created. ``id_map`` maps every template id to its copy."""

    id_map: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    created: dict[str, int] = field(default_factory=dict)
    pipeline_ids: list[uuid.UUID] = field(default_factory=list)
    ai_pipeline_ids: list[uuid.UUID] = field(default_factory=list)

    def count(self, kind: str) -> None:
        self.created[kind] = self.created.get(kind, 0) + 1

    @property
    def non_ai_pipeline_ids(self) -> list[uuid.UUID]:
        needs_ai = set(self.ai_pipeline_ids)
        return [item for item in self.pipeline_ids if item not in needs_ai]
