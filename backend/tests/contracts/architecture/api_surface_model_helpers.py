"""Model-lifecycle proof helpers for the API surface contract."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def modeling_boundary_helper_specs(factory: Callable[..., Any]) -> tuple[Any, ...]:
    return (
        factory(
            requirement="project_policy",
            name="bind_platform_model",
            module="backend/modules/modeling/publication_bindings.py",
            required_calls=frozenset(
                {
                    "require_publications",
                    "verify_project_access",
                    "enforce_project_policy",
                    "register_intent",
                }
            ),
            rationale=(
                "Shared model binding requires consumer model.write/model.release and current "
                "project write policy before sealing the local deployment's serving intent."
            ),
        ),
        factory(
            requirement="user_scope",
            name="bind_platform_model",
            module="backend/modules/modeling/publication_bindings.py",
            required_calls=frozenset({"inference_actor"}),
            rationale=(
                "The local model, version, release and deployment retain the actual consumer actor."
            ),
        ),
        factory(
            requirement="domain_event",
            name="bind_platform_model",
            module="backend/modules/modeling/publication_bindings.py",
            required_calls=frozenset({"create_model_card_revision"}),
            rationale=(
                "The shared pin creates its immutable approved local card through the canonical "
                "card service and its persisted governance event in the binding transaction."
            ),
        ),
        factory(
            requirement="project_policy",
            name="require_resolution_run_model_reads",
            module="backend/modules/ontology/identity_resolution/model_result_access.py",
            required_calls=frozenset({"_require_resolution_run_model_reads"}),
            rationale=(
                "Historical M2 results require the current viewer's original model and "
                "consumed-input read or export floors without new inference authority."
            ),
        ),
        *(
            factory(
                requirement="project_policy",
                name=name,
                module="backend/modules/ontology/identity_resolution/decision_result_access.py",
                required_calls=frozenset(calls),
                rationale=(
                    "Copied resolution outputs retain their exact original run, model and "
                    "input floors after human review, branch promotion or nullable-link deletion."
                ),
            )
            for name, calls in (
                (
                    "require_decision_model_reads",
                    {"read_model_origin", "_origin_run", "require_resolution_run_model_reads"},
                ),
                (
                    "require_history_model_reads",
                    {"read_model_origin", "_origin_run", "require_decision_model_reads"},
                ),
                ("require_candidate_model_reads", {"require_resolution_run_model_reads"}),
                ("require_proposal_model_reads", {"require_decision_model_reads"}),
                ("require_project_decision_model_reads", {"require_decision_model_reads"}),
            )
        ),
        factory(
            requirement="project_policy",
            name="committed_review_receipt",
            module="backend/api/admin_entity/resolution_review_disclosure.py",
            required_calls=frozenset({"require_decision_model_reads"}),
            rationale=(
                "Only a post-commit original-result refusal can replace review output with "
                "a typed committed-action receipt; pre-action authorization stays strict."
            ),
        ),
        factory(
            requirement="project_policy",
            name="_require_model_export",
            module="backend/api/admin_entity/resolution_corrections.py",
            required_calls=frozenset({"require_decision_model_reads"}),
            rationale=(
                "Correction exports enforce the original run's captured and current export "
                "requirements before bytes and again at page disclosure."
            ),
        ),
        factory(
            requirement="project_policy",
            name="require_run_model_authority",
            module=(
                "backend/modules/ontology/identity_resolution/candidates/model_asset_encoder.py"
            ),
            required_calls=frozenset({"current_native_model_actor", "validate_model_delegation"}),
            rationale=(
                "Manual M2 retry requires current native admission and the exact saved "
                "contract identity before changing run state; execution rechecks "
                "model/source access."
            ),
        ),
        *(
            factory(
                requirement=requirement,
                name="_model",
                module="backend/api/modeling/ide_routes.py",
                required_calls=frozenset(
                    {"_model_or_404", "verify_project_irb_active", "verify_project_export_controls"}
                ),
                rationale=(
                    "Model editor access and each runtime lease renewal require model.train "
                    "and current project write policy."
                ),
            )
            for requirement in ("project_access", "project_role", "project_policy")
        ),
        factory(
            requirement="project_access",
            name="_model_or_404",
            module="backend/api/modeling/routes.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale=(
                "Model reads resolve the owning project through the named model capability "
                "and return the same not-found response for absent and unauthorized rows."
            ),
        ),
        factory(
            requirement="project_role",
            name="_model_or_404",
            module="backend/api/modeling/routes.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale="Every model action names its read, train, write, or release capability.",
        ),
        factory(
            requirement="tenant_context",
            name="_admin_tenant_id",
            module="backend/api/modeling/compute_admin_routes.py",
            required_calls=frozenset({"get_tenant_id"}),
            rationale=(
                "Model compute administration resolves the ambient tenant first and "
                "uses the authenticated user's tenant only outside an override scope."
            ),
        ),
        factory(
            requirement="auth_protocol",
            name="authenticated_runner",
            module="backend/api/modeling/runner_auth.py",
            required_calls=frozenset({"authenticate_runner_token"}),
            rationale=(
                "A runner request is authenticated only by its bearer token, matched by "
                "SHA-256 digest to one enabled runner; branch-scoped requests are refused."
            ),
        ),
        factory(
            requirement="tenant_context",
            name="authenticated_runner",
            module="backend/api/modeling/runner_auth.py",
            required_calls=frozenset({"set_request_tenant_id"}),
            rationale="The runner's own tenant becomes the request's tenant scope.",
        ),
        factory(
            requirement="domain_event",
            name="create_model_card_revision",
            module="backend/modules/modeling/cards.py",
            required_calls=frozenset({"publish_and_persist"}),
            rationale=(
                "The model-card service persists the immutable revision and its "
                "governance event in the caller's transaction."
            ),
        ),
        factory(
            requirement="project_access",
            name="_model_or_404",
            module="backend/api/modeling/serving_routes.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale=(
                "Live model operations resolve the owning project through an explicit "
                "model capability."
            ),
        ),
        factory(
            requirement="project_role",
            name="_model_or_404",
            module="backend/api/modeling/serving_routes.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale="Every live model operation names its read, infer, or release capability.",
        ),
        factory(
            requirement="project_access",
            name="_deployment_or_404",
            module="backend/api/modeling/serving_routes.py",
            required_calls=frozenset({"_model_or_404"}),
            rationale=(
                "Deployment identifiers are resolved only through their access-checked "
                "parent model."
            ),
        ),
        factory(
            requirement="project_role",
            name="_deployment_or_404",
            module="backend/api/modeling/serving_routes.py",
            required_calls=frozenset({"_model_or_404"}),
            rationale=(
                "Deployment reads and mutations preserve the caller action's model capability."
            ),
        ),
        factory(
            requirement="tenant_context",
            name="_tenant_id",
            module="backend/api/modeling/serving_admin_routes.py",
            required_calls=frozenset({"get_tenant_id"}),
            rationale=(
                "Serving administration resolves the ambient tenant before the "
                "authenticated fallback."
            ),
        ),
        factory(
            requirement="project_policy",
            name="require_serving_intent",
            module="backend/modules/modeling/serving_intents.py",
            required_calls=frozenset({"serving_reader"}),
            rationale=(
                "Serving intent requires the private original admission and a fresh governed "
                "current reader, including model, source, IRB and export authority."
            ),
        ),
        factory(
            requirement="project_policy",
            name="read_saved_response",
            module="backend/modules/modeling/inference_response.py",
            required_calls=frozenset({"require_serving_intent"}),
            rationale=(
                "Saved inference bytes recheck the original serving floor and current project "
                "policy before and after complete storage disclosure."
            ),
        ),
    )


__all__ = ["modeling_boundary_helper_specs"]
