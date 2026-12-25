"""Guest sign-in entry points and their deliberately limited bootstrap scope."""


def guest_boundary_helper_specs(spec_type):
    return (
        spec_type(
            requirement="capability_token",
            name="public_app_entry",
            module="backend/api/public_apps/scope.py",
            required_calls=frozenset({"_resolve_and_admit"}),
            rationale=(
                "Sign-in entry resolves a live publication and its project/tenant, then admits "
                "the request in that publication's concurrency lane without reading project data. "
                "The separate sign-in handler verifies a one-use credential "
                "before issuing a session."
            ),
        ),
    )
