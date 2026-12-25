"""Stripe webhook proof helpers for the API surface contract."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def billing_boundary_helper_specs(factory: Callable[..., Any]) -> tuple[Any, ...]:
    return (
        factory(
            requirement="auth_protocol",
            name="_process",
            module="backend/api/billing.py",
            required_calls=frozenset({"verify_event"}),
            rationale="Stripe deliveries are processed only after signature verification.",
        ),
        factory(
            requirement="auth_protocol",
            name="verify_event",
            module="backend/modules/billing/webhook.py",
            required_calls=frozenset({"construct_event"}),
            rationale=(
                "Stripe's timestamped HMAC over the exact body is checked against the "
                "deployment's webhook secret before the payload is parsed."
            ),
        ),
    )
