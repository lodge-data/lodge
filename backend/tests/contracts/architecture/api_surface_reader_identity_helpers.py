"""Reviewed public and collaboration reader identity boundaries."""


def reader_identity_boundary_helper_specs(spec):
    return (
        spec(
            requirement="capability_token",
            name="_public_graph_scope_or_404",
            module="backend/api/embeds/public_graph.py",
            required_calls=frozenset({"embed_reader_scope"}),
            rationale=(
                "Public graph reads resolve publication, tenant, workspace, and projection "
                "scope only after validating an interactive-network capability token."
            ),
        ),
        spec(
            requirement="capability_token",
            name="_public_analysis_request",
            module="backend/api/embeds/public_graph_analysis.py",
            required_calls=frozenset({"assert_analysis_request_owner"}),
            rationale=(
                "An interactive embed may inspect or cancel only its own signed analysis "
                "request for the exact projection; packed requests are refused."
            ),
        ),
        spec(
            requirement="capability_token",
            name="_build_public_binary_graph_response",
            module="backend/api/embeds/public_graph.py",
            required_calls=frozenset({"_public_graph_scope_or_404"}),
            rationale=(
                "Public binary graph reads revalidate the interactive-network "
                "capability and released projection inside the worker thread that "
                "builds or retrieves the packed artifact."
            ),
        ),
        spec(
            requirement="capability_token",
            name="embed_reader_scope",
            module="backend/modules/embeds/service.py",
            required_calls=frozenset(
                {
                    "verify_embed_token",
                    "_assert_embed_token_active",
                    "principal_scope",
                    "tenant_scope",
                }
            ),
            rationale="A verified, active embed capability establishes only its guest identity.",
        ),
        spec(
            requirement="capability_token",
            name="realtime_principal_scope",
            module="backend/api/realtime/principal.py",
            required_calls=frozenset({"_verify_asset_access", "principal_scope", "tenant_scope"}),
            rationale=(
                "Signed collaboration callbacks restore the active user and current asset access."
            ),
        ),
        spec(
            requirement="domain_event",
            name="_audit_document_event",
            module="backend/api/realtime/internal.py",
            required_calls=frozenset({"publish_and_persist", "build_domain_event"}),
            rationale=("Collaboration audit events retain their branch after Main control writes."),
        ),
    )
