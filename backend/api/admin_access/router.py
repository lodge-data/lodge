"""Router composition for access administration."""

from fastapi import APIRouter

from backend.api.admin_access.benchmark_jobs import router as benchmark_jobs_router
from backend.api.admin_access.benchmarks import router as benchmarks_router
from backend.api.admin_access.change_sets import router as change_sets_router
from backend.api.admin_access.check import router as check_router
from backend.api.admin_access.dimensions import router as dimensions_router
from backend.api.admin_access.input_approvals import router as input_approvals_router
from backend.api.admin_access.marking_configuration import router as marking_configuration_router
from backend.api.admin_access.marking_jobs import router as marking_jobs_router
from backend.api.admin_access.marking_operators import router as marking_operators_router
from backend.api.admin_access.options import router as options_router
from backend.api.admin_access.people import router as people_router
from backend.api.admin_access.persona_checks import router as persona_checks_router
from backend.api.admin_access.resolution_reviews import router as resolution_reviews_router
from backend.api.admin_access.rules import router as rules_router
from backend.api.admin_access.sealed import router as sealed_router
from backend.api.admin_access.sources import router as sources_router
from backend.api.admin_access.unify import router as unify_router
from backend.api.admin_access.view_as import router as view_as_router
from backend.api.admin_access.view_as_personas import router as view_as_personas_router
from backend.api.admin_access.who_sees_what import router as who_sees_what_router

router = APIRouter(prefix="/admin/access", tags=["admin", "access"])
router.include_router(dimensions_router)
router.include_router(unify_router)
router.include_router(rules_router)
router.include_router(people_router)
router.include_router(check_router)
router.include_router(change_sets_router)
router.include_router(who_sees_what_router)
router.include_router(view_as_router)
router.include_router(view_as_personas_router)
router.include_router(persona_checks_router)
router.include_router(options_router)
router.include_router(benchmarks_router)
router.include_router(benchmark_jobs_router)

router.include_router(sources_router)
router.include_router(input_approvals_router)
router.include_router(resolution_reviews_router)
router.include_router(sealed_router)

router.include_router(marking_configuration_router)
router.include_router(marking_jobs_router)
router.include_router(marking_operators_router)
