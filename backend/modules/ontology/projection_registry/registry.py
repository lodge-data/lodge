"""Registry for ontology projection stages and projectors."""

from __future__ import annotations

from dataclasses import dataclass

from backend.modules.assets import AssetKind


class OntologyProjectorRegistryError(ValueError):
    """Raised when projector registration or lookup is invalid."""


class OntologyProjectorAlreadyRegisteredError(OntologyProjectorRegistryError):
    """Raised when two projectors claim the same registry key."""


class OntologyProjectorNotFoundError(OntologyProjectorRegistryError):
    """Raised when a projector key is not registered."""


@dataclass(frozen=True)
class OntologyProjectorDefinition:
    """Stable manifest for a projector the policy runner may execute."""

    key: str
    label: str
    stage: str
    source_asset_kind: AssetKind
    target_asset_key: str
    output_asset_kind: AssetKind
    description: str

    def __post_init__(self) -> None:
        for field_name in ("key", "label", "stage", "target_asset_key", "description"):
            value = getattr(self, field_name)
            if not str(value or "").strip():
                raise OntologyProjectorRegistryError(f"{field_name} must be nonempty")
        if not isinstance(self.source_asset_kind, AssetKind):
            object.__setattr__(
                self,
                "source_asset_kind",
                AssetKind(str(self.source_asset_kind)),
            )
        if not isinstance(self.output_asset_kind, AssetKind):
            object.__setattr__(
                self,
                "output_asset_kind",
                AssetKind(str(self.output_asset_kind)),
            )


_PROJECTORS: dict[str, OntologyProjectorDefinition] = {}


def register_ontology_projector(
    definition: OntologyProjectorDefinition,
) -> OntologyProjectorDefinition:
    """Register one ontology projector definition."""

    existing = _PROJECTORS.get(definition.key)
    if existing is not None and existing != definition:
        raise OntologyProjectorAlreadyRegisteredError(
            f"ontology projector {definition.key!r} is already registered"
        )
    _PROJECTORS[definition.key] = definition
    return definition


def get_ontology_projector(key: str) -> OntologyProjectorDefinition:
    """Return a registered projector definition."""

    try:
        return _PROJECTORS[key]
    except KeyError as exc:
        raise OntologyProjectorNotFoundError(
            f"ontology projector {key!r} is not registered"
        ) from exc


def all_ontology_projectors() -> tuple[OntologyProjectorDefinition, ...]:
    """Return all registered ontology projectors in deterministic order."""

    return tuple(_PROJECTORS[key] for key in sorted(_PROJECTORS))


def _clear_ontology_projectors() -> None:
    """Test-only helper for registry isolation."""

    _PROJECTORS.clear()


__all__ = [
    "OntologyProjectorAlreadyRegisteredError",
    "OntologyProjectorDefinition",
    "OntologyProjectorNotFoundError",
    "OntologyProjectorRegistryError",
    "_clear_ontology_projectors",
    "all_ontology_projectors",
    "get_ontology_projector",
    "register_ontology_projector",
]
