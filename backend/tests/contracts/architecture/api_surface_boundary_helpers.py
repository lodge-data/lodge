"""Blessed API boundary helper registry for surface inventory contracts."""

from __future__ import annotations

from dataclasses import dataclass

from backend.api.auth.tenant_capabilities import TENANT_CAPABILITY_GATES
from backend.tests.contracts.architecture.api_surface_access_admin_helpers import (
    access_admin_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_billing_helpers import (
    billing_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_connector_helpers import (
    connector_oauth_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_entity_helpers import (
    entity_write_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_guest_helpers import (
    guest_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_library_helpers import (
    library_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_lineage_helpers import (
    lineage_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_machine_intake_helpers import (
    machine_intake_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_model_helpers import (
    modeling_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_ontology_studio_helpers import (
    ontology_studio_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_pipeline_helpers import (
    pipeline_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_project_deletion_helpers import (
    project_deletion_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_reader_identity_helpers import (
    reader_identity_boundary_helper_specs,
)
from backend.tests.contracts.architecture.api_surface_snapshot_helpers import (
    snapshot_boundary_helper_specs,
)

SURFACE_REQUIREMENTS = {
    "auth_protocol",
    "authenticated_user",
    # Tenant-scoped administration. Distinct from "system_admin": require_admin
    # used to answer both questions with one boolean, so entries recorded it under
    # the system-admin requirement even for routes a customer's own administrator
    # should reach. Naming them apart is the point of the split.
    "tenant_capability",
    "capability_token",
    "domain_event",
    "internal_token",
    "oauth_state",
    "project_access",
    "project_policy",
    "project_role",
    "provenance",
    "system_admin",
    "tenant_context",
    "user_scope",
}

AUTHENTICATED_USER_FRONT_DOORS = {
    "get_current_user",
    # get_current_user for routes a browser opens as a page: renews an expired
    # session from its refresh cookie, or redirects to sign-in, before the same check.
    "navigation_user",
    "require_admin",
    # require_tenant_capability depends on get_current_user, so a route gated on
    # it has proved an authenticated caller without naming get_current_user itself.
    *TENANT_CAPABILITY_GATES,
}
TENANT_CAPABILITY_FRONT_DOORS = set(TENANT_CAPABILITY_GATES)
PROJECT_ACCESS_FRONT_DOORS = {
    "_load_definition_project",
    "verify_asset_capability",
    "verify_project_capability",
    "load_notebook_with_access",
    "load_schedule_with_access",
    "verify_document_access",
    "verify_project_access",
    "visible_project_ids",
}
PROJECT_ROLE_FRONT_DOORS = {
    "verify_file_creation",
    # Still NAMED "project_role" although nothing ranks a role any more: renaming
    # the bucket would rewrite the requirements list of every project-gated entry
    # in the inventory for no behaviour change. The migration it was named for is
    # over -- the ranking front door was deleted once the last of its 150 call
    # sites moved, and test_legacy_role_helpers_are_gone keeps it deleted -- so
    # this set has exactly one member.
    "verify_project_capability",
    "verify_asset_capability",
}
SYSTEM_ADMIN_FRONT_DOORS = {
    "require_foundry_operator",
    "require_admin",
    "require_system_admin",
    "verify_system_admin_user",
}
AUTH_PROTOCOL_FRONT_DOORS = {
    "accept_and_provision",
    # OAuth 2.1 authorization server for MCP clients (backend/api/oauth).
    "authenticate_client",
    "register_client",
    "validate_authorization_request",
    "verify_consent",
    "authenticate_password",
    "bootstrap_initial_admin",
    "complete_oauth",
    # Sign in with Microsoft (backend/api/auth/microsoft.py): state, nonce and
    # PKCE are bound to the browser session; the ID token's signature,
    # audience, nonce and per-tenant issuer are checked before any account.
    "microsoft_authorization_url",
    "complete_microsoft_signin",
    # Sign in with Google (backend/api/auth/google.py): the same state, nonce
    # and PKCE binding; the ID token's RS256 signature (Google's JWKS),
    # issuer, audience, nonce and email_verified are checked before any account.
    "google_authorization_url",
    "complete_google_signin",
    # Microsoft Marketplace webhook (backend/api/marketplace/microsoft.py): an
    # Entra token for Lodge's fulfillment app from the Marketplace API app in
    # Lodge's own tenant, then the operation is re-read from Microsoft.
    "validate_service_token",
    "complete_webauthn_assertion",
    "complete_webauthn_registration",
    "create_or_refresh_signup",
    "check_reset_rate",
    "consume_password_setup_token",
    # Login email change (backend/core/auth/email_change.py): the single-use,
    # expiring link token sent to the new address is looked up by its SHA-256
    # hash under a row lock before the account's email changes.
    "confirm_email_change",
    "create_session",
    "refresh_session",
    "issue_tokens",
    "start_webauthn_assertion",
    "start_webauthn_registration",
    "verify_external_signature",
}
CAPABILITY_TOKEN_FRONT_DOORS = {
    # A published app's link: resolve_publication behind a uniform 404, then
    # admission in the publication's own lane (backend/api/public_apps/scope.py).
    "admitted_public_app",
    "audited_public_app",
    "redeem_embed_token",
    "redeem_share_link",
    "validate_embed_token",
    "validate_embed_render_session",
    "validate_capability_token",
    "verify_download_token",
    "verify_resource_download_token",
    "verify_media_token",
    "verify_capability_token",
}
INTERNAL_TOKEN_FRONT_DOORS = {
    "require_internal_token",
    "verify_internal_token",
}
OAUTH_STATE_FRONT_DOORS = {
    "complete_oauth",
    "start_oauth",
}
PROJECT_POLICY_FRONT_DOORS = {
    "enforce_project_policy",
    "record_project_disclosure",
    "verify_project_export_controls",
    "verify_project_irb_active",
}
DOMAIN_EVENT_FRONT_DOORS = {
    "emit_domain_event",
    "publish",
    "publish_and_persist",
    "publish_asset_created",
}
PROVENANCE_FRONT_DOORS = {
    "delete_edge",
    "emit_qda_attachment_lineage",
    "record_asset_state_write",
    "record_citations",
    "record_edge",
    "record_materialization",
    "record_run_output",
    "update_edge",
}
USER_SCOPE_FRONT_DOORS = {
    "current_user_id",
    "parse_actor",
}
TENANT_CONTEXT_FRONT_DOORS = {
    "get_request_tenant_id",
    "get_tenant_id",
    "require_tenant_context",
    "tenant_filter",
    "with_tenant_scope",
}


@dataclass(frozen=True)
class BoundaryHelperSpec:
    requirement: str
    name: str
    module: str
    required_calls: frozenset[str]
    rationale: str


BOUNDARY_HELPER_SPECS = (
    *snapshot_boundary_helper_specs(BoundaryHelperSpec),
    BoundaryHelperSpec(
        requirement="project_role",
        name="verify_file_creation",
        module="backend/core/auth/file_creation.py",
        required_calls=frozenset({"resolve_project_authz", "verify_project_access"}),
        rationale=(
            "New-file creation requires asset.upload or the existing content-write capability, "
            "resolved under the current caller/project confinement. Promotion additionally "
            "requires source ownership for upload-only callers."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_access",
        name="_member_may_open",
        module="backend/api/public_apps/organization_sessions.py",
        required_calls=frozenset({"member_viewer", "workspace_is_visible"}),
        rationale=(
            "An organization member's credential for a hosted app is minted only "
            "when row security, read as that member, shows them the app's "
            "workspace; the public routes repeat the same check on every read."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_access",
        name="readable_file_or_404",
        module="backend/api/files/access.py",
        required_calls=frozenset(
            {
                "verify_project_capability",
                "file_or_404",
                "uploaded_directly_by",
                "cited_on_readable_entity",
                "verify_project_export_controls",
            }
        ),
        rationale=(
            "File byte reads verify project authority and bind its tenant, then serve a file to "
            "asset.read.content holders, its own direct uploader, or readers of "
            "an entity citing it as media evidence; every denial is a 404."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_access",
        name="load_owned_conversation_across_branches",
        module="backend/api/research/conversation_runtime.py",
        required_calls=frozenset({"verify_project_access"}),
        rationale=(
            "Run attach, status, and Stop resolve one caller-owned conversation "
            "by exact id across branch namespaces, then verify access to its project."
        ),
    ),
    *lineage_boundary_helper_specs(BoundaryHelperSpec),
    BoundaryHelperSpec(
        requirement="project_role",
        name="authorize_asset_restore",
        module="backend/api/assets/archive.py",
        required_calls=frozenset({"verify_asset_capability"}),
        rationale=(
            "The one definition of who may restore an archived asset: the restore "
            "route enforces it and the admin archived-asset list filters by it."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_policy",
        name="authorize_asset_restore",
        module="backend/api/assets/archive.py",
        required_calls=frozenset({"verify_project_irb_active", "verify_project_export_controls"}),
        rationale="Asset restore applies the ASSET_WRITE_CONTENT IRB and export-control policy.",
    ),
    BoundaryHelperSpec(
        requirement="project_policy",
        name="create_edit_session",
        module="backend/api/document_workspaces/edit_sessions.py",
        required_calls=frozenset({"_load_workspace_for_edit"}),
        rationale=(
            "Edit-session refresh delegates document-workspace policy checks to the "
            "session creator."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_role",
        name="create_edit_session",
        module="backend/api/document_workspaces/edit_sessions.py",
        required_calls=frozenset({"_load_workspace_for_edit"}),
        rationale=(
            "Edit-session refresh delegates document-workspace role checks to the session creator."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_access",
        name="_verify_workspace",
        module="backend/api/document_workspaces/helpers.py",
        required_calls=frozenset({"verify_asset_capability"}),
        rationale=("Document-workspace route wrappers delegate access to capability verification."),
    ),
    BoundaryHelperSpec(
        requirement="project_policy",
        name="_verify_workspace",
        module="backend/api/document_workspaces/helpers.py",
        required_calls=frozenset({"verify_project_export_controls"}),
        rationale="Document-workspace route wrappers enforce workspace read/write export policy.",
    ),
    BoundaryHelperSpec(
        requirement="project_role",
        name="_verify_workspace",
        module="backend/api/document_workspaces/helpers.py",
        required_calls=frozenset({"verify_asset_capability"}),
        rationale=("Document-workspace route wrappers verify the capability the mode requires."),
    ),
    BoundaryHelperSpec(
        requirement="project_access",
        name="_load_project",
        module="backend/api/projects/ontology.py",
        required_calls=frozenset({"verify_project_access"}),
        rationale=(
            "Project ontology route wrappers return projects only through access verification."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_access",
        name="_load_mapping_with_access",
        module="backend/api/network/mapping.py",
        required_calls=frozenset({"service_load_mapping_with_access"}),
        rationale=(
            "Network mapping route wrappers delegate project access to the shared mapping loader."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_access",
        name="_load_conversation_for_owner",
        module="backend/api/research/tabs.py",
        required_calls=frozenset({"parse_actor", "verify_project_access"}),
        rationale=(
            "Research tab routes load only the caller's conversation and then verify "
            "project access."
        ),
    ),
    BoundaryHelperSpec(
        requirement="provenance",
        name="update_app_workspace",
        module="backend/modules/app_workspaces/service.py",
        required_calls=frozenset({"create_version", "record_asset_state_write"}),
        rationale=(
            "React app source and dependency edits snapshot the complete prior state and bind "
            "an attributed provenance operation before protected JSONB content is changed."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_role",
        name="_verify_write_access",
        module="backend/api/workspaces/app_ide_sessions.py",
        required_calls=frozenset({"verify_asset_capability"}),
        rationale="App IDE lifecycle routes require app.ide.session on every call.",
    ),
    BoundaryHelperSpec(
        requirement="project_policy",
        name="_verify_write_access",
        module="backend/api/workspaces/app_ide_sessions.py",
        required_calls=frozenset({"verify_project_export_controls", "verify_project_irb_active"}),
        rationale="App IDE lifecycle routes enforce governed content-write policy.",
    ),
    BoundaryHelperSpec(
        requirement="provenance",
        name="save_ide_session",
        module="backend/modules/app_workspaces/ide_sessions.py",
        required_calls=frozenset({"update_app_workspace"}),
        rationale=(
            "An IDE filesystem save re-enters the versioned app-workspace mutation gateway "
            "instead of writing protected source columns directly."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_policy",
        name="enforce_entity_content_read",
        module="backend/api/ontology/entity_read_policy.py",
        required_calls=frozenset({"verify_project_export_controls"}),
        rationale="Ontology entity data-plane reads enforce export controls before content work.",
    ),
    BoundaryHelperSpec(
        requirement="project_policy",
        name="record_entity_content_disclosure",
        module="backend/api/ontology/entity_read_policy.py",
        required_calls=frozenset({"record_project_disclosure"}),
        rationale=(
            "Successful ontology entity data-plane reads record request-attributed FERPA "
            "disclosures through the central project-policy boundary."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_policy",
        name="record_entity_content_disclosures",
        module="backend/api/ontology/entity_read_policy.py",
        required_calls=frozenset({"record_project_disclosure"}),
        rationale=(
            "Reads that answer across projects record one request-attributed FERPA "
            "disclosure per project shown, through the central project-policy boundary."
        ),
    ),
    BoundaryHelperSpec(
        requirement="provenance",
        name="attach_entity_sources",
        module="backend/modules/ontology/entity_source_links.py",
        required_calls=frozenset({"record_edge"}),
        rationale=(
            "Resolved-entity source assignments persist as canonical branch-scoped asset "
            "edges with source locators and emitter attribution."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_access",
        name="verify_asset_capability",
        module="backend/core/auth/asset_capability.py",
        required_calls=frozenset({"verify_project_capability", "denied_operations"}),
        rationale=(
            "Asset routes resolve project capability, read the asset under row-level "
            "security and require its write operation for mutations, all through one "
            "non-disclosing boundary."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_role",
        name="require_org_publish_capability",
        module="backend/api/publications/helpers.py",
        required_calls=frozenset({"verify_project_capability"}),
        rationale=(
            "Organization-wide publication requires the dedicated project capability; "
            "personal publication remains governed by publication.create."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_role",
        name="verify_asset_capability",
        module="backend/core/auth/asset_capability.py",
        required_calls=frozenset({"verify_project_capability", "denied_operations"}),
        rationale=(
            "Asset access requirements never elevate authority; the helper requires the "
            "route's product capability before evaluating the asset's own requirements."
        ),
    ),
    BoundaryHelperSpec(
        requirement="project_access",
        name="verify_transform_access",
        module="backend/api/transforms/helpers.py",
        required_calls=frozenset({"verify_asset_capability"}),
        rationale="Transform routes share the capability-and-asset-access boundary.",
    ),
    BoundaryHelperSpec(
        requirement="project_role",
        name="verify_transform_access",
        module="backend/api/transforms/helpers.py",
        required_calls=frozenset({"verify_asset_capability"}),
        rationale="Transform mutations retain their action-specific capability gate.",
    ),
    BoundaryHelperSpec(
        requirement="domain_event",
        name="create_video_workspace",
        module="backend/modules/assets/video_workspace_open.py",
        required_calls=frozenset({"publish_asset_created"}),
        rationale=(
            "Opening a video's first workspace publishes the asset-created event; the "
            "open-video route and the video markers pipeline step share this creation."
        ),
    ),
    BoundaryHelperSpec(
        requirement="provenance",
        name="create_video_workspace",
        module="backend/modules/assets/video_workspace_open.py",
        required_calls=frozenset({"record_edge"}),
        rationale=(
            "A new video workspace records its Video-to-workspace derived_from edge with "
            "the caller's emitter attribution."
        ),
    ),
    *guest_boundary_helper_specs(BoundaryHelperSpec),
    *library_boundary_helper_specs(BoundaryHelperSpec),
    *reader_identity_boundary_helper_specs(BoundaryHelperSpec),
    *entity_write_boundary_helper_specs(BoundaryHelperSpec),
    *connector_oauth_boundary_helper_specs(BoundaryHelperSpec),
    *billing_boundary_helper_specs(BoundaryHelperSpec),
    *machine_intake_boundary_helper_specs(BoundaryHelperSpec),
    *modeling_boundary_helper_specs(BoundaryHelperSpec),
    *pipeline_boundary_helper_specs(BoundaryHelperSpec),
    *project_deletion_boundary_helper_specs(BoundaryHelperSpec),
    *access_admin_boundary_helper_specs(BoundaryHelperSpec),
    *ontology_studio_boundary_helper_specs(BoundaryHelperSpec),
)

BOUNDARY_HELPERS_BY_REQUIREMENT: dict[str, set[str]] = {}
for spec in BOUNDARY_HELPER_SPECS:
    BOUNDARY_HELPERS_BY_REQUIREMENT.setdefault(spec.requirement, set()).add(spec.name)

REQUIREMENT_HELPERS = {
    "auth_protocol": AUTH_PROTOCOL_FRONT_DOORS,
    "authenticated_user": AUTHENTICATED_USER_FRONT_DOORS,
    "capability_token": CAPABILITY_TOKEN_FRONT_DOORS,
    "domain_event": DOMAIN_EVENT_FRONT_DOORS | {"build_domain_event"},
    "internal_token": INTERNAL_TOKEN_FRONT_DOORS,
    "oauth_state": OAUTH_STATE_FRONT_DOORS,
    "project_access": PROJECT_ACCESS_FRONT_DOORS,
    "project_policy": PROJECT_POLICY_FRONT_DOORS,
    "project_role": PROJECT_ROLE_FRONT_DOORS,
    "tenant_capability": TENANT_CAPABILITY_FRONT_DOORS,
    "provenance": PROVENANCE_FRONT_DOORS,
    "system_admin": SYSTEM_ADMIN_FRONT_DOORS,
    "tenant_context": TENANT_CONTEXT_FRONT_DOORS,
    "user_scope": USER_SCOPE_FRONT_DOORS
    | {
        "complete_oauth",
        "get_current_user",
        "require_admin",
    },
}
for requirement, helpers in BOUNDARY_HELPERS_BY_REQUIREMENT.items():
    REQUIREMENT_HELPERS.setdefault(requirement, set()).update(helpers)

PROOFED_REQUIREMENTS = frozenset(REQUIREMENT_HELPERS)
