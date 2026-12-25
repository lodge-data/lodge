"""Shared entity-write proof helpers for the API surface contract."""

from collections.abc import Callable
from typing import Any


def entity_write_boundary_helper_specs(factory: Callable[..., Any]) -> tuple[Any, ...]:
    return (
        factory(
            requirement="project_access",
            name="read_entity_ref",
            module="backend/api/ontology/entity_ref_reads.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale=(
                "Every by-id entity read verifies the capability in the entity's owning project "
                "before it resolves the id through the identity resolver."
            ),
        ),
        factory(
            requirement="project_role",
            name="read_entity_ref",
            module="backend/api/ontology/entity_ref_reads.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale=(
                "Every by-id entity read verifies the capability in the entity's owning project "
                "before it resolves the id through the identity resolver."
            ),
        ),
        factory(
            requirement="project_policy",
            name="apply_entity_profile_update",
            module="backend/api/ontology/entity_profile_writes.py",
            required_calls=frozenset({"enforce_entity_content_read"}),
            rationale="Single and bulk profile edits delegate every per-entity gate to one writer.",
        ),
        factory(
            requirement="project_role",
            name="apply_entity_profile_update",
            module="backend/api/ontology/entity_profile_writes.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale="Single and bulk profile edits delegate every per-entity gate to one writer.",
        ),
        factory(
            requirement="user_scope",
            name="apply_entity_profile_update",
            module="backend/api/ontology/entity_profile_writes.py",
            required_calls=frozenset({"parse_actor"}),
            rationale="Single and bulk profile edits delegate every per-entity gate to one writer.",
        ),
    )
