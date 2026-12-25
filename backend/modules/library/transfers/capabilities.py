"""The complete transfers each Library item type supports, and the reason for each refusal.

This table is the only declaration of which items can be copied or downloaded.
Admission enforces it and Library listings publish it to clients, so a menu can
never offer an operation the server refuses for that kind.
"""

from __future__ import annotations

from typing import Literal

from backend.modules.assets import AssetKind

TransferOperation = Literal["copy", "download"]

# Every kind is either supported or refused here; a contract test keeps the
# table exhaustive as asset kinds are added.
REFUSALS: dict[TransferOperation, dict[AssetKind, str]] = {
    "copy": {
        AssetKind.ONTOLOGY_WORKSPACE: "The Data Map is a project tool, not a file.",
        AssetKind.ONTOLOGY_STUDIO: "The Data Map is a project tool, not a file.",
        AssetKind.ENTITY: "An ontology record represents one real-world identity.",
        AssetKind.RELATIONSHIP: "An ontology relationship represents one recorded fact.",
        AssetKind.ONTOLOGY_OPERATION: "An operation is immutable execution evidence.",
        AssetKind.MODEL_STUDIO: "The Model workspace is the project's single shared workspace.",
        AssetKind.NETWORK_GRAPH_PROJECTION: (
            "A network projection is a generated cache. Copy its mapping or network workspace."
        ),
        AssetKind.PUBLISHED_DATASET: (
            "A publication is the immutable citation of one published snapshot. "
            "Publish its source again to create another."
        ),
        AssetKind.TABULAR_ONTOLOGY_MAPPING: (
            "A tabular mapping is a version of its table's ontology mapping. "
            "Create a new version from the table instead."
        ),
        AssetKind.CONVERSATION: "A conversation is the private record of one agent session.",
    },
    "download": {
        AssetKind.ONTOLOGY_WORKSPACE: "Export it from the Data Map instead.",
        AssetKind.ONTOLOGY_STUDIO: "Export it from the Data Map instead.",
        AssetKind.NETWORK_GRAPH_PROJECTION: (
            "A network projection is a generated cache. Download its mapping or network workspace."
        ),
    },
}
_STRUCTURE = ("folder", "shortcut")


def refusal(item_type: str, operation: TransferOperation) -> str | None:
    """Why ``operation`` is unavailable for this item type, or None when it is supported."""
    if item_type in _STRUCTURE:
        return None
    try:
        kind = AssetKind(item_type)
    except ValueError:
        return "This item cannot be transferred"
    return REFUSALS[operation].get(kind)


def supported_transfers(item_type: str) -> list[TransferOperation]:
    operations: tuple[TransferOperation, ...] = ("copy", "download")
    return [operation for operation in operations if refusal(item_type, operation) is None]
