"""Connector OAuth proof helpers for the API surface contract."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def connector_oauth_boundary_helper_specs(factory: Callable[..., Any]) -> tuple[Any, ...]:
    return (
        factory(
            requirement="project_access",
            name="owned_account",
            module="backend/api/connectors/account_credentials.py",
            required_calls=frozenset({"verify_project_access", "authorize_credential_edit"}),
            rationale=(
                "Account sign-in maintenance requires its human owner in the project "
                "tenant and applies content-write policy."
            ),
        ),
        factory(
            requirement="project_role",
            name="owned_account",
            module="backend/api/connectors/account_credentials.py",
            required_calls=frozenset({"verify_project_access", "authorize_credential_edit"}),
            rationale=(
                "Account sign-in maintenance requires its human owner in the project "
                "tenant and applies content-write policy."
            ),
        ),
        factory(
            requirement="project_policy",
            name="owned_account",
            module="backend/api/connectors/account_credentials.py",
            required_calls=frozenset({"verify_project_access", "authorize_credential_edit"}),
            rationale=(
                "Account sign-in maintenance requires its human owner in the project "
                "tenant and applies content-write policy."
            ),
        ),
        factory(
            requirement="user_scope",
            name="owned_account",
            module="backend/api/connectors/account_credentials.py",
            required_calls=frozenset({"verify_project_access", "authorize_credential_edit"}),
            rationale=(
                "Account sign-in maintenance requires its human owner in the project "
                "tenant and applies content-write policy."
            ),
        ),
        factory(
            requirement="auth_protocol",
            name="_accept",
            module="backend/api/connectors/webhooks.py",
            required_calls=frozenset({"accept_webhook"}),
            rationale="Provider receipt delegates to connector-scoped signature authentication.",
        ),
        factory(
            requirement="auth_protocol",
            name="accept_webhook",
            module="backend/core/connectors/webhooks/receipt.py",
            required_calls=frozenset({"load_connector_credentials", "verify_provider_webhook"}),
            rationale="Active Main connectors require their provider's signature protocol.",
        ),
        factory(
            requirement="project_policy",
            name="_accept",
            module="backend/api/connectors/webhooks.py",
            required_calls=frozenset({"accept_webhook"}),
            rationale="Receipt applies workspace sync policy before storing source data.",
        ),
        factory(
            requirement="project_policy",
            name="accept_webhook",
            module="backend/core/connectors/webhooks/receipt.py",
            required_calls=frozenset({"enforce_project_policy"}),
            rationale="Webhook ingestion is governed as workspace synchronization.",
        ),
        factory(
            requirement="tenant_context",
            name="_accept",
            module="backend/api/connectors/webhooks.py",
            required_calls=frozenset({"accept_webhook"}),
            rationale="Receipt derives tenant and project from the authenticated connector.",
        ),
        factory(
            requirement="tenant_context",
            name="accept_webhook",
            module="backend/core/connectors/webhooks/receipt.py",
            required_calls=frozenset({"tenant_scope"}),
            rationale="The signing secret cannot supply or override the receiving tenant/project.",
        ),
        factory(
            requirement="project_role",
            name="create_connector_in_session",
            module="backend/api/connectors/create.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale="All connector creation entry points require project write capability.",
        ),
        factory(
            requirement="project_policy",
            name="create_connector_in_session",
            module="backend/api/connectors/create.py",
            required_calls=frozenset(
                {"verify_project_irb_active", "verify_project_export_controls"}
            ),
            rationale="Connector creation checks compliance before storing or binding credentials.",
        ),
        factory(
            requirement="project_role",
            name="require_disconnect_allowed",
            module="backend/api/connectors/disconnect.py",
            required_calls=frozenset(
                {"verify_project_access", "verify_project_capability", "require_connection_owner"}
            ),
            rationale="Removing a connection requires project access and its login's owner.",
        ),
        factory(
            requirement="project_policy",
            name="require_disconnect_allowed",
            module="backend/api/connectors/disconnect.py",
            required_calls=frozenset(
                {"verify_project_irb_active", "verify_project_export_controls"}
            ),
            rationale="Removing a connection applies the content-write IRB and export policies.",
        ),
        factory(
            requirement="project_role",
            name="disconnect_connection",
            module="backend/api/connectors/disconnect.py",
            required_calls=frozenset({"require_disconnect_allowed"}),
            rationale="Every connection removal runs the shared removal checks first.",
        ),
        factory(
            requirement="project_policy",
            name="disconnect_connection",
            module="backend/api/connectors/disconnect.py",
            required_calls=frozenset({"require_disconnect_allowed"}),
            rationale="Every connection removal runs the shared removal checks first.",
        ),
        factory(
            requirement="project_role",
            name="authorize_credential_edit",
            module="backend/api/connectors/credentials.py",
            required_calls=frozenset({"require_connection_owner", "verify_project_capability"}),
            rationale="Changing a connection's sign-in requires its owner and project write.",
        ),
        factory(
            requirement="project_policy",
            name="authorize_credential_edit",
            module="backend/api/connectors/credentials.py",
            required_calls=frozenset(
                {"verify_project_irb_active", "verify_project_export_controls"}
            ),
            rationale="Credential edits apply the content-write IRB and export-control policies.",
        ),
        factory(
            requirement="project_access",
            name="start_oauth",
            module="backend/api/connectors/oauth.py",
            required_calls=frozenset({"verify_project_access"}),
            rationale="Connector OAuth start verifies caller access to the target project.",
        ),
        factory(
            requirement="project_policy",
            name="start_oauth",
            module="backend/api/connectors/oauth.py",
            required_calls=frozenset(
                {"verify_project_export_controls", "verify_project_irb_active"}
            ),
            rationale=(
                "Connector OAuth start enforces write policy before starting credential flow."
            ),
        ),
        factory(
            requirement="project_role",
            name="start_oauth",
            module="backend/api/connectors/oauth.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale=(
                "Connector OAuth start requires the asset.write.content capability on the "
                "target project."
            ),
        ),
        factory(
            requirement="oauth_state",
            name="start_oauth",
            module="backend/api/connectors/oauth.py",
            required_calls=frozenset({"generate_state"}),
            rationale="Connector OAuth start generates server-side CSRF state.",
        ),
        factory(
            requirement="project_access",
            name="_oauth_app_tenant",
            module="backend/api/connectors/oauth_apps.py",
            required_calls=frozenset({"verify_project_access"}),
            rationale=(
                "Connector OAuth app setup scoped to a project verifies caller access to "
                "that project before answering for its tenant."
            ),
        ),
        factory(
            requirement="project_role",
            name="_oauth_app_tenant",
            module="backend/api/connectors/oauth_apps.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale=(
                "Connector OAuth app setup scoped to a project requires connector.read, "
                "the same capability as the authorize route."
            ),
        ),
        factory(
            requirement="tenant_context",
            name="_oauth_app_tenant",
            module="backend/api/connectors/oauth_apps.py",
            required_calls=frozenset({"get_tenant_id"}),
            rationale=(
                "Connector OAuth app setup without a project answers for the caller's "
                "ambient request tenant."
            ),
        ),
        factory(
            requirement="tenant_capability",
            name="can_configure_tenant_oauth_client",
            module="backend/api/connectors/oauth_apps.py",
            required_calls=frozenset({"has_tenant_capability"}),
            rationale=(
                "Writing a tenant's connector OAuth app requires an admin or the "
                "tenant.integration.manage capability on that exact tenant."
            ),
        ),
        factory(
            requirement="auth_protocol",
            name="complete_oauth",
            module="backend/api/connectors/oauth.py",
            required_calls=frozenset({"exchange_code_for_credentials", "callback_identity"}),
            rationale=(
                "Connector OAuth callback exchanges the authorization code through the "
                "provider protocol and restores the validated handshake owner's database identity."
            ),
        ),
        factory(
            requirement="oauth_state",
            name="complete_oauth",
            module="backend/api/connectors/oauth.py",
            required_calls=frozenset({"get"}),
            rationale="Connector OAuth callback validates state from the server-side session.",
        ),
        factory(
            requirement="project_policy",
            name="complete_oauth",
            module="backend/api/connectors/oauth.py",
            required_calls=frozenset(
                {"verify_project_export_controls", "verify_project_irb_active"}
            ),
            rationale="Connector OAuth callback enforces write policy before storing credentials.",
        ),
        factory(
            requirement="project_role",
            name="complete_oauth",
            module="backend/api/connectors/oauth.py",
            required_calls=frozenset({"verify_project_capability"}),
            rationale=(
                "Connector OAuth callback rechecks project access before storing "
                "credentials, on the same capability the authorize half requires."
            ),
        ),
        factory(
            requirement="user_scope",
            name="complete_oauth",
            module="backend/api/connectors/oauth.py",
            required_calls=frozenset({"UUID"}),
            rationale=(
                "Connector OAuth callback scopes credential writes to the user id stored "
                "at authorize time."
            ),
        ),
    )
