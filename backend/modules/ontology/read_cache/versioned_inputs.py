"""Inputs still versioned by the shared response cache after access retirement."""

from backend.migrations import read_version_triggers as historical

VERSIONED_TABLES = tuple(
    spec
    for spec in historical.VERSIONED_TABLES
    if spec.table not in {"subject_scope_policies", "access_marking_assignments"}
)


def installed_trigger_count(*, relationships: bool = False) -> int:
    """Require only triggers whose input tables still belong to the live cache."""
    tables = historical.RELATIONSHIP_VERSIONED_TABLES if relationships else VERSIONED_TABLES
    pointers = 0 if relationships else len(historical.POINTER_TABLES)
    return len(tables) * len(historical.trigger_names()) + pointers
