"""Library request wrappers retain project capability and policy checks."""

from typing import Any


def library_boundary_helper_specs(spec: Any) -> tuple:
    module = "backend/api/library/common.py"
    requests = tuple(
        spec(
            requirement=requirement,
            name=name,
            module=module,
            required_calls=calls,
            rationale=rationale,
        )
        for name in ("read_context", "write_context")
        for requirement, calls, rationale in (
            (
                "project_access",
                frozenset({"verify_project_access", "verify_project_capability"}),
                "Library requests admit the exact project and required current capability.",
            ),
            (
                "project_policy",
                frozenset({"verify_project_export_controls"})
                | (
                    frozenset({"verify_project_irb_active"})
                    if name == "write_context"
                    else frozenset()
                ),
                "Library request policy checks use the read or write operation "
                "before content work.",
            ),
        )
    )
    return requests + (
        spec(
            requirement="capability_token",
            name="verify_library_download_token",
            module="backend/modules/library/transfers/download_tokens.py",
            required_calls=frozenset({"verify_purpose_token"}),
            rationale=(
                "Archive redemption verifies an expiring, purpose-bound signed key, "
                "job and initiating viewer binding."
            ),
        ),
        *(
            spec(
                requirement=requirement,
                name="library_download_or_404",
                module="backend/modules/library/transfers/download.py",
                required_calls=frozenset({"library_download_scope", "_check_archive_sources"}),
                rationale=(
                    "Archive redemption restores the live viewer and rechecks exact job "
                    "ownership, project policy, every original/reference and retained "
                    "disclosure requirement."
                ),
            )
            for requirement in ("project_access", "project_policy")
        ),
        *(
            spec(
                requirement=requirement,
                name="_stage",
                module="backend/api/library/downloads.py",
                required_calls=frozenset(
                    {"viewer_binding_scope", "library_download_or_404", "project_storage_scope"}
                ),
                rationale=(
                    "The download thread retains live viewer, exact archive and project "
                    "storage scope around pre/post content admission."
                ),
            )
            for requirement in ("project_access", "project_policy")
        ),
    )
