"""Project Studio identity and private-view boundary proofs."""

from collections.abc import Callable
from typing import Any


def ontology_studio_boundary_helper_specs(factory: Callable[..., Any]) -> tuple[Any, ...]:
    specs = []
    for requirement in ("project_access", "project_role"):
        for name, module, calls in (
            ("get_workspace_row", "backend/api/workspaces/ontology.py", {"studio_view"}),
            ("studio_view", "backend/modules/ontology/studio.py", {"resolve_studio_project"}),
            (
                "resolve_studio_project",
                "backend/modules/ontology/studio.py",
                {"verify_project_capability", "verify_asset_capability"},
            ),
        ):
            specs.append(
                factory(
                    requirement=requirement,
                    name=name,
                    module=module,
                    required_calls=frozenset(calls),
                    rationale=(
                        "Studio uses project capabilities; "
                        "legacy identifiers retain asset admission."
                    ),
                )
            )
    specs.append(
        factory(
            requirement="user_scope",
            name="save_private_view",
            module="backend/modules/ontology/studio.py",
            required_calls=frozenset({"parse_actor", "record_event"}),
            rationale=(
                "View settings are saved only for the authenticated person "
                "with an actor-bound audit event."
            ),
        )
    )
    return tuple(specs)
