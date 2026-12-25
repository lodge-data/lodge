"""Enterprise API router registry.

Keeping private routers in one registry makes it obvious which API surfaces are
part of the commercial/deployment overlay and keeps ``backend.main`` from
accreting private imports one at a time.
"""

from __future__ import annotations

from fastapi import APIRouter

from backend.enterprise.api.admin_audit_destinations import (
    router as admin_audit_destinations_router,
)
from backend.enterprise.api.admin_billing_reports import router as admin_billing_reports_router
from backend.enterprise.api.admin_branding import (
    admin_router as admin_branding_router,
)
from backend.enterprise.api.admin_branding import (
    public_router as branding_public_router,
)
from backend.enterprise.api.admin_cost_attribution import router as admin_cost_attribution_router
from backend.enterprise.api.admin_invitations import router as admin_invitations_router
from backend.enterprise.api.admin_invoices import router as admin_invoices_router
from backend.enterprise.api.admin_scim import router as admin_scim_router
from backend.enterprise.api.admin_tenant_domains import (
    admin_router as admin_tenant_domains_router,
)
from backend.enterprise.api.admin_tenant_domains import (
    proof_router as custom_domain_proof_router,
)
from backend.enterprise.api.admin_tenant_oidc import router as admin_tenant_oidc_router
from backend.enterprise.api.admin_tenant_quotas import router as admin_tenant_quotas_router
from backend.enterprise.api.admin_tenant_usage_dashboard import (
    router as admin_tenant_usage_dashboard_router,
)
from backend.enterprise.api.admin_tenants import router as admin_tenants_router
from backend.enterprise.api.compliance import compliance_routers
from backend.enterprise.api.foundry_managed_deployments import (
    router as foundry_managed_deployments_router,
)
from backend.enterprise.api.oidc import router as oidc_router
from backend.enterprise.api.saml import router as saml_router
from backend.enterprise.api.scim import router as scim_router


def enterprise_routers() -> tuple[APIRouter, ...]:
    return (
        oidc_router,
        saml_router,
        admin_audit_destinations_router,
        *compliance_routers(),
        admin_billing_reports_router,
        admin_invoices_router,
        admin_branding_router,
        admin_cost_attribution_router,
        branding_public_router,
        admin_invitations_router,
        foundry_managed_deployments_router,
        admin_scim_router,
        admin_tenant_domains_router,
        custom_domain_proof_router,
        admin_tenant_oidc_router,
        admin_tenant_quotas_router,
        admin_tenant_usage_dashboard_router,
        admin_tenants_router,
        scim_router,
    )


__all__ = ["enterprise_routers"]
