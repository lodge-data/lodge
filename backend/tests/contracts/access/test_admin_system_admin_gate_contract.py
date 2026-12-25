"""Sacred contract: operator-only admin surfaces require a system admin.

``require_admin`` only checks ``is_admin``. Because onboarding creates a
tenant-scoped admin for every tenant (``is_admin=True`` with a home
``tenant_id``), a bare ``Depends(require_admin)`` on a router that reads or
mutates the tenant registry, another tenant's data, or deployment-global
infrastructure is a cross-tenant escalation: the tenant admin passes the
gate and reaches everyone's data.

The routers below operate exclusively on global / cross-tenant infrastructure
that a tenant admin has no legitimate reason to touch. They must gate every
route on ``require_system_admin`` (admin AND no active tenant scope). This
contract fails if any of them regains a bare ``require_admin`` route, which
would silently reopen the escalation.

Tenant self-service admin surfaces (managing one's own users, retention
policies, glossary, etc.) deliberately keep ``require_admin`` and instead
scope their queries to the caller's tenant; those are covered by their own
per-route tests, not this file.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]

# Routers whose every route is operator-only. A bare ``require_admin`` here is
# a cross-tenant escalation; the gate must be ``require_system_admin``.
OPERATOR_ONLY_ROUTERS = [
    "backend/api/admin/tenant_ai_funding.py",
    # Enterprise tenant registry + cross-tenant billing/usage/quotas/invites.
    "backend/enterprise/api/admin_tenants/core.py",
    "backend/enterprise/api/admin_tenants/secrets.py",
    "backend/enterprise/api/admin_tenants/email.py",
    "backend/enterprise/api/admin_tenants/lifecycle.py",
    "backend/enterprise/api/admin_tenants/shares.py",
    "backend/enterprise/api/admin_tenants/exports.py",
    "backend/enterprise/api/admin_cost_attribution.py",
    "backend/enterprise/api/admin_tenant_usage_dashboard.py",
    "backend/enterprise/api/admin_billing_reports.py",
    "backend/enterprise/api/admin_tenant_quotas.py",
    "backend/enterprise/api/admin_invitations.py",
    # Global platform infrastructure.
    "backend/api/admin/platform/config.py",
    "backend/api/admin/platform/secrets.py",
    "backend/api/admin/platform/models.py",
    "backend/api/admin/data_assets/table_listing.py",
    "backend/api/admin/data_assets/tables.py",
    # Global operations console + audit chain.
    "backend/api/admin/operations/scheduled.py",
    "backend/api/admin/operations/usage.py",
    "backend/api/admin/operations/sessions.py",
    "backend/api/admin/operations/health.py",
    "backend/api/admin/operations/slo.py",
    "backend/api/admin/operations/traces.py",
    "backend/api/admin/operations/profiling.py",
    "backend/api/admin/operations/synthetic_probes.py",
    "backend/api/admin/audit/__init__.py",
    "backend/api/admin/audit/chain.py",
    # Whole-database backups + disaster-recovery infra.
    "backend/api/admin_backups/__init__.py",
    "backend/api/admin_backups/restore.py",
    "backend/api/admin_dr/__init__.py",
    "backend/api/admin_dr/walg.py",
    "backend/api/admin_dr/object_storage_drills.py",
]


def _depends_callee_names(tree: ast.AST) -> list[str]:
    """Return the callee names of every ``Depends(<name>)`` in the module."""
    names: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (isinstance(func, ast.Name) and func.id == "Depends") or (
            isinstance(func, ast.Attribute) and func.attr == "Depends"
        ):
            if node.args and isinstance(node.args[0], ast.Name):
                names.append(node.args[0].id)
    return names


def test_row_tenant_visibility_scopes_tenant_admin_but_not_system_admin() -> None:
    """The helper Bucket-2 self-service routes use to confine row access."""
    import uuid

    from fastapi import HTTPException

    from backend.api.deps import assert_row_tenant_visible
    from backend.core.middleware.tenant_context import tenant_scope

    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()

    # Tenant-scoped admin: same-tenant row is visible, other-tenant row 404s.
    with tenant_scope(tenant_a):
        assert_row_tenant_visible(tenant_a)  # no raise
        with pytest.raises(HTTPException) as exc:
            assert_row_tenant_visible(tenant_b, detail="User not found")
        assert exc.value.status_code == 404
        assert exc.value.detail == "User not found"

    # System admin (no ambient tenant scope): unrestricted, sees every tenant.
    assert_row_tenant_visible(tenant_a)
    assert_row_tenant_visible(tenant_b)
    assert_row_tenant_visible(None)


@pytest.mark.parametrize("rel_path", OPERATOR_ONLY_ROUTERS)
def test_operator_only_router_requires_system_admin(rel_path: str) -> None:
    path = REPO_ROOT / rel_path
    assert path.exists(), f"operator-only router no longer exists: {rel_path}"
    tree = ast.parse(path.read_text(), filename=str(path))
    dependency_names = _depends_callee_names(tree)
    assert "require_admin" not in dependency_names, (
        f"{rel_path} uses Depends(require_admin) on an operator-only surface; "
        "a tenant-scoped admin would pass it and reach cross-tenant data. "
        "Use require_system_admin, or move the route to a tenant-scoped surface."
    )
