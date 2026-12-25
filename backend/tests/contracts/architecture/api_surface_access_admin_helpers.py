"""Governance administration wrappers with explicit identity and tenant boundaries."""

from typing import Any


def access_admin_boundary_helper_specs(spec: Any) -> tuple:
    module = "backend/api/admin_access/common.py"
    result = [
        spec(
            requirement="project_access",
            name="require_project",
            module=module,
            required_calls=frozenset({"tenant_clause", "authorize_admin_read"}),
            rationale=(
                "Governance routes load the exact tenant-owned project and admit only "
                "signed current-principal metadata reads."
            ),
        )
    ]
    result.append(
        spec(
            requirement="project_access",
            name="load_project",
            module="backend/api/admin_access/change_sets.py",
            required_calls=frozenset({"verify_project_access", "require_project"}),
            rationale=(
                "Access change routes confine a project-scoped key to its own projects, "
                "then load the exact tenant-owned project and admit signed metadata reads."
            ),
        )
    )
    for name in ("check_draft", "save_draft"):
        result.append(
            spec(
                requirement="project_access",
                name=name,
                module="backend/api/admin_access/change_sets.py",
                required_calls=frozenset({"load_project"}),
                rationale=(
                    "Shared by the drafting routes and the in-app agent: loads the project "
                    "through load_project before validating or saving a draft."
                ),
            )
        )
    for name in ("require_access_observer", "require_access_operator"):
        result.extend(
            (
                spec(
                    requirement="authenticated_user",
                    name=name,
                    module=module,
                    required_calls=frozenset({"Depends"}),
                    rationale=(
                        "The access observer/operator dependency authenticates "
                        "its interactive principal."
                    ),
                ),
                spec(
                    requirement="tenant_capability",
                    name=name,
                    module=module,
                    required_calls=frozenset({"has_tenant_capability"}),
                    rationale=(
                        "The wrapper admits only its explicit access governance "
                        "capabilities in the active tenant."
                    ),
                ),
            )
        )
    for requirement in ("project_access", "project_role"):
        result.append(
            spec(
                requirement=requirement,
                name="_admit",
                module="backend/api/assets/sharing.py",
                required_calls=frozenset({"verify_project_capability", "accountable_actor"}),
                rationale=(
                    "Asset sharing requires the exact project's sharing capability and "
                    "an interactive person before scoped signed admission."
                ),
            )
        )
    marking_module = "backend/modules/permissions/data_access/marking_operator.py"
    global_marking = (
        "list_operated_markings",
        "list_marking_projects",
        "list_my_marking_approvals",
    )
    scoped_marking = (
        "list_marking_assignments",
        "assign_marking",
        "remove_marking_assignment",
        "list_marking_clearances",
        "set_marking_clearance",
        "list_marking_sealed_requirements",
        "approve_marking_sealed_removal",
        "withdraw_marking_sealed_approval",
        "get_marking_job",
        "list_marking_jobs",
        "cancel_marking_job",
        "retry_marking_job",
        "list_marking_principals",
        "list_marking_vocabulary",
        "create_marking",
        "update_marking",
        "delete_marking",
        "list_marking_authorities",
        "set_marking_authority",
        "remove_marking_authority",
    )
    for name in (*global_marking, *scoped_marking):
        for requirement in (
            ("tenant_context",) if name in global_marking else ("tenant_context", "project_access")
        ):
            result.append(
                spec(
                    requirement=requirement,
                    name=name,
                    module=marking_module,
                    required_calls=frozenset(
                        {"_command" if name in global_marking else "_project_command"}
                    ),
                    rationale=(
                        "The fixed-audience signed marking receiver binds the current "
                        "interactive actor, "
                        "transaction, tenant, project, key and exact action. SQL rechecks "
                        "original configuration "
                        "capability or current exact-key authority without a project "
                        "policy read receipt."
                    ),
                )
            )
    result.append(
        spec(
            requirement="capability_token",
            name="verify_data_export_download_token",
            module="backend/modules/tenants/data_export_tokens.py",
            required_calls=frozenset({"verify_purpose_token"}),
            rationale=(
                "Organization export redemption verifies an expiring, purpose-bound signed "
                "archive key, export, organization and issuing administrator binding."
            ),
        )
    )
    return tuple(result)
