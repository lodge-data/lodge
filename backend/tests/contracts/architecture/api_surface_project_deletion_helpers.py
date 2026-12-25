"""Project deletion control routes retain their project and caller boundaries."""


def project_deletion_boundary_helper_specs(spec):
    module = "backend/api/projects/deletions.py"
    return tuple(
        spec(
            requirement=requirement,
            name=name,
            module=module,
            required_calls=frozenset(calls),
            rationale=rationale,
        )
        for requirement, name, calls, rationale in (
            (
                "project_role",
                "authorize_deletion",
                {"verify_project_capability"},
                "Project deletion requires the project.delete capability.",
            ),
            (
                "project_policy",
                "authorize_deletion",
                {"verify_project_irb_active", "verify_project_export_controls"},
                "Project destruction enforces Main-only, IRB and export-control write policy.",
            ),
            (
                "project_role",
                "enqueue_deletion",
                {"authorize_deletion"},
                "Enqueue authorizes destruction before persisting or dispatching the request.",
            ),
            (
                "project_policy",
                "enqueue_deletion",
                {"authorize_deletion"},
                "Enqueue retains the same destruction policy enforced again by the worker.",
            ),
            (
                "user_scope",
                "enqueue_deletion",
                {"parse_actor"},
                "The deletion request retains its authenticated initiator.",
            ),
            (
                "project_role",
                "visible_deletion",
                {"verify_project_capability"},
                (
                    "Controls require project.delete while the project exists; "
                    "after removal only the initiator or system admin can reach the retained job."
                ),
            ),
            (
                "user_scope",
                "visible_deletion",
                {"parse_actor"},
                "Retained jobs enforce caller, tenant and API key project confinement.",
            ),
        )
    )
