"""Compliance reports and administration of regulated-data programs."""

from fastapi import APIRouter

from backend.enterprise.api.compliance.evidence import router as evidence_router
from backend.enterprise.api.compliance.export_controls import router as export_controls_router
from backend.enterprise.api.compliance.ferpa import router as ferpa_router
from backend.enterprise.api.compliance.irb import router as irb_router
from backend.enterprise.api.compliance.security_review import router as security_review_router


def compliance_routers() -> tuple[APIRouter, ...]:
    return (
        evidence_router,
        security_review_router,
        export_controls_router,
        ferpa_router,
        irb_router,
    )


__all__ = ["compliance_routers"]
