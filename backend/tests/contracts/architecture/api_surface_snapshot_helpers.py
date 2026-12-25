"""Snapshot insertion retains project and actor boundaries."""


def snapshot_boundary_helper_specs(spec):
    return (
        spec(
            requirement="project_access",
            name="_insert_snapshot",
            module="backend/api/workspaces/snapshots.py",
            required_calls=frozenset({"_resolve_workspace_project"}),
            rationale="Snapshot insertion resolves project access before writing.",
        ),
        spec(
            requirement="user_scope",
            name="_insert_snapshot",
            module="backend/api/workspaces/snapshots.py",
            required_calls=frozenset({"parse_actor"}),
            rationale="Snapshot insertion records the authenticated actor.",
        ),
    )
