"""Declarative connection dependencies shared by actions and automation steps."""

from pydantic import ValidationError

from backend.core.connectors.security.grants import supported_actions
from backend.core.connectors.security.requirements import ConnectionRequirement


def connection_requirement(config: dict, *, inferred=None, background=False):
    """Explicit requirements can add access, never weaken an adapter's requirements."""
    raw = config.get("connection")
    declared = None
    if raw is not None:
        if not isinstance(raw, dict) or set(raw) - {"connector_type", "actions"}:
            raise ValueError("Connection must declare a service and its required permissions.")
        try:
            declared = ConnectionRequirement.model_validate({**raw, "background": background})
        except ValidationError as exc:
            raise ValueError(
                "Connection must declare a service and its required permissions."
            ) from exc
        if not set(declared.actions) <= set(supported_actions(declared.connector_type)):
            raise ValueError("Connection requests unsupported service permissions.")
        from backend.core.connectors.sources import SourceRegistry
        from backend.core.connectors.sources.registry import SourceRegistryError

        try:
            SourceRegistry.get(declared.connector_type)
        except SourceRegistryError as exc:
            raise ValueError("Connection names an unknown service.") from exc
    if inferred and declared:
        if inferred.connector_type != declared.connector_type:
            raise ValueError("Connection service must match the action's service.")
        return inferred.model_copy(
            update={"actions": list(dict.fromkeys([*inferred.actions, *declared.actions]))}
        )
    return declared or inferred
