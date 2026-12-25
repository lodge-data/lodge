"""Tests for the OpenAPI dump that feeds the TypeScript SDK.

The SDK's correctness is downstream of the spec's correctness, and
the spec is downstream of the FastAPI route + Pydantic model
declarations. These tests pin the contract: that ``app.openapi()``
returns a valid OpenAPI 3.x document with non-empty paths and
schemas, that representative endpoints are present, and that
auth-related schemas are exported (so the SDK's auth flows stay
buildable when the routes change).

We don't run the npm generator here — that's an operator-side
step. The doc + this contract test together give us the
guarantee the generator will succeed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]


@pytest.fixture(scope="module")
def openapi_spec() -> dict:
    """Run ``scripts/generate_openapi.py`` in a subprocess and return
    the parsed spec. Subprocess isolation ensures the generation env-
    var defaults (placeholder DB / Redis / notebooks dir) don't leak
    into other tests in this process."""
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
        out_path = Path(tmp.name)
    try:
        env = os.environ.copy()
        env.setdefault("LODGE_SECRET_KEY", "k10-codegen-secret-not-for-prod-use")
        env.setdefault("PYTHONPATH", str(REPO_ROOT))
        subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "generate_openapi.py"),
                "--out",
                str(out_path),
            ],
            check=True,
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
        )
        return json.loads(out_path.read_text())
    finally:
        out_path.unlink(missing_ok=True)


class TestSpecShape:
    def test_is_openapi_3(self, openapi_spec: dict) -> None:
        version = openapi_spec.get("openapi", "")
        assert version.startswith("3."), (
            f"Expected OpenAPI 3.x, got {version!r}. Older versions break "
            "OpenAPI Generator."
        )

    def test_has_paths(self, openapi_spec: dict) -> None:
        paths = openapi_spec.get("paths", {})
        # The Lodge surface is large (~500 paths). A near-empty
        # spec means an env-var stub broke route registration —
        # catch it before the generator silently produces a stub
        # SDK.
        assert len(paths) > 100, (
            f"Spec has only {len(paths)} paths — likely a generation-time "
            "import failure dropped most routers."
        )

    def test_has_components_schemas(self, openapi_spec: dict) -> None:
        schemas = openapi_spec.get("components", {}).get("schemas", {})
        assert len(schemas) > 50, (
            f"Spec has only {len(schemas)} component schemas — likely a "
            "Pydantic model registration failure."
        )


class TestRepresentativeEndpoints:
    """A handful of stable endpoints that ANY non-broken spec must
    list. Failures here mean a router didn't register, which means
    the SDK regenerator will silently drop that surface."""

    def test_auth_login_present(self, openapi_spec: dict) -> None:
        assert "/api/auth/login" in openapi_spec["paths"]

    def test_admin_tenants_present(self, openapi_spec: dict) -> None:
        assert "/api/admin/tenants" in openapi_spec["paths"]

    def test_api_keys_present(self, openapi_spec: dict) -> None:
        assert "/api/api-keys" in openapi_spec["paths"]

    def test_recent_k_series_endpoints_present(self, openapi_spec: dict) -> None:
        # Pin one path from each recent enterprise-auth module so a
        # regression that drops the whole module surfaces here rather
        # than at SDK regeneration time.
        for path in [
            "/api/admin/tenants/onboard",
            "/api/admin/scim/group-role-mappings",
            "/api/auth/mfa/setup",
            "/api/auth/webauthn/register/options",
            "/api/auth/me/sessions",
            "/api/api-keys/scopes",
        ]:
            assert path in openapi_spec["paths"], (
                f"Expected {path} in spec — enterprise auth route missing"
            )

    def test_direct_timeseries_observation_contract_present(self, openapi_spec: dict) -> None:
        path = "/api/ontology/entities/{entity_id}/timeseries/{property_name}/observations"
        assert path in openapi_spec["paths"]
        schemas = openapi_spec["components"]["schemas"]
        observation = schemas["DirectObservationInput"]["properties"]
        assert {"observed_at", "valid_from", "valid_to", "value", "value_type"} <= set(
            observation
        )


class TestSchemaIntegrity:
    """The SDK's Generated.* types are derived from these schemas;
    a missing or malformed reference shows up as a build error in
    the generated TypeScript, not at runtime."""

    def test_no_unresolved_refs(self, openapi_spec: dict) -> None:
        """Walk the spec and assert every ``$ref`` resolves to an
        existing component."""
        components = openapi_spec.get("components", {}).get("schemas", {})

        def collect_refs(node: object) -> list[str]:
            out: list[str] = []
            if isinstance(node, dict):
                ref = node.get("$ref")
                if isinstance(ref, str):
                    out.append(ref)
                for value in node.values():
                    out.extend(collect_refs(value))
            elif isinstance(node, list):
                for item in node:
                    out.extend(collect_refs(item))
            return out

        refs = collect_refs(openapi_spec)
        unresolved: list[str] = []
        for ref in refs:
            if not ref.startswith("#/components/schemas/"):
                continue
            name = ref.split("/")[-1]
            if name not in components:
                unresolved.append(ref)
        assert not unresolved, f"Unresolved component refs: {unresolved[:5]}..."
