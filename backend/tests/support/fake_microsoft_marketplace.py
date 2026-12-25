"""An in-memory Microsoft SaaS Fulfillment API for tests.

Installs over ``backend.modules.billing.marketplace.client``: every caller
reaches Microsoft through that module's functions.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace

from backend.modules.billing.marketplace import client
from backend.modules.billing.marketplace.client import (
    MarketplaceApiError,
    Operation,
    Party,
    Subscription,
)

BUYER_TENANT = "11111111-1111-1111-1111-111111111111"


@dataclass
class FakeMarketplace:
    subscriptions: dict[str, Subscription] = field(default_factory=dict)
    tokens: dict[str, str] = field(default_factory=dict)
    operations: dict[str, Operation] = field(default_factory=dict)
    activated: list[str] = field(default_factory=list)
    reports: list[tuple[str, str, bool]] = field(default_factory=list)
    activate_fails: bool = False
    report_fails: bool = False

    def add_subscription(
        self,
        *,
        plan_id: str = "starter",
        status: str = "PendingFulfillmentStart",
        object_id: str = "buyer-1",
        email: str | None = "dana@plant.example",
        name: str | None = "Badger Steel",
    ) -> tuple[Subscription, str]:
        """A purchase and the landing-page token that resolves to it."""
        party = Party(tenant_id=BUYER_TENANT, object_id=object_id, email=email)
        subscription = Subscription(
            id=str(uuid.uuid4()),
            name=name,
            offer_id="lodge",
            plan_id=plan_id,
            status=status,
            is_test=True,
            purchaser=party,
            beneficiary=party,
        )
        self.subscriptions[subscription.id] = subscription
        token = f"token-{subscription.id}"
        self.tokens[token] = subscription.id
        return subscription, token

    def set(self, subscription_id: str, **changes: object) -> None:
        self.subscriptions[subscription_id] = replace(
            self.subscriptions[subscription_id], **changes
        )

    def add_operation(
        self, subscription_id: str, action: str, *, plan_id: str | None = None
    ) -> Operation:
        operation = Operation(
            id=str(uuid.uuid4()),
            subscription_id=subscription_id,
            action=action,
            plan_id=plan_id,
        )
        self.operations[operation.id] = operation
        return operation

    def resolve(self, token: str) -> Subscription:
        if token not in self.tokens:
            raise MarketplaceApiError("bad token", status=400)
        return self.subscriptions[self.tokens[token]]

    def get_subscription(self, subscription_id: str) -> Subscription:
        if subscription_id not in self.subscriptions:
            raise MarketplaceApiError("not found", status=404)
        return self.subscriptions[subscription_id]

    def activate(self, subscription_id: str) -> None:
        if self.activate_fails:
            raise MarketplaceApiError("unavailable", status=500)
        self.activated.append(subscription_id)
        self.set(subscription_id, status="Subscribed")

    def get_operation(self, subscription_id: str, operation_id: str) -> Operation:
        operation = self.operations.get(operation_id)
        if operation is None or operation.subscription_id != subscription_id:
            raise MarketplaceApiError("not found", status=404)
        return operation

    def report_operation(self, subscription_id: str, operation_id: str, *, succeeded: bool) -> None:
        if self.report_fails:
            raise MarketplaceApiError("unavailable", status=500)
        self.reports.append((subscription_id, operation_id, succeeded))


def install_fake_marketplace(monkeypatch) -> FakeMarketplace:
    fake = FakeMarketplace()
    monkeypatch.setattr(client.settings, "microsoft_marketplace_tenant_id", "lodge-tenant")
    monkeypatch.setattr(client.settings, "microsoft_marketplace_client_id", "fulfillment-app")
    monkeypatch.setattr(client.settings, "microsoft_marketplace_client_secret", "secret")
    for name in ("resolve", "get_subscription", "activate", "get_operation", "report_operation"):
        monkeypatch.setattr(client, name, getattr(fake, name))
    return fake


__all__ = ["BUYER_TENANT", "FakeMarketplace", "install_fake_marketplace"]
