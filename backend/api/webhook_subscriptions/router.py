"""Router assembly for webhook subscription routes."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.webhook_subscriptions.crud import router as crud_router
from backend.api.webhook_subscriptions.deliveries import router as deliveries_router
from backend.api.webhook_subscriptions.test_delivery import router as test_delivery_router

router = APIRouter(tags=["webhooks"])
router.include_router(crud_router, prefix="/webhook-subscriptions")
router.include_router(test_delivery_router, prefix="/webhook-subscriptions")
router.include_router(deliveries_router, prefix="/webhook-subscriptions")
