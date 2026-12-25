"""Asset lifecycle event drift guards.

Creatable workspaces are assets. Their creation must publish the same
canonical ``asset.created`` event so webhooks, activity, search, and
future consumers can subscribe once instead of learning every route's
private verb.
"""

from __future__ import annotations

import ast
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.webhook_subscriptions.event_types import WEBHOOK_EVENT_TYPES
from backend.core.registry import all_workspace_modules
from backend.models.communications.webhook_deliveries import WebhookDelivery
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.modules.webhooks.dispatcher import PostResult, dispatch_recent_events
from backend.modules.webhooks.service import encrypt_secret, verb_matches_patterns

pytestmark = [pytest.mark.contract, pytest.mark.usefixtures("async_redis")]

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_API = REPO_ROOT / "backend" / "api"
LIFECYCLE_HELPER = "publish_asset_created"
_SECRET = "contract-secret-sixteen-chars"

# Creation through helpers or non-obvious branches still needs an
# explicit guard. Most routes are caught by model-constructor AST scans.
REQUIRED_CREATE_FUNCTIONS: dict[str, set[str]] = {
    "backend/api/document_workspaces/project.py": {
        "open_document_workspace_for_source",
    },
}


def _creatable_workspace_model_names() -> set[str]:
    return {
        module.model_loader().__name__ for module in all_workspace_modules() if module.creatable
    }


def _api_files() -> list[Path]:
    return sorted(BACKEND_API.rglob("*.py"))


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _is_post_route(node: ast.AsyncFunctionDef | ast.FunctionDef) -> bool:
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(target, ast.Attribute) and target.attr == "post":
            return True
    return False


def _is_create_or_copy_function(node: ast.AsyncFunctionDef | ast.FunctionDef) -> bool:
    lowered = node.name.lower()
    return any(token in lowered for token in ("create", "copy", "clone", "instantiate"))


def _function_calls(node: ast.AsyncFunctionDef | ast.FunctionDef) -> set[str]:
    calls: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            name = _call_name(child.func)
            if name:
                calls.add(name)
    return calls


def _function_constructs_creatable_workspace(
    node: ast.AsyncFunctionDef | ast.FunctionDef,
    creatable_models: set[str],
) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Call) and _call_name(child.func) in creatable_models:
            return True
    return False


def test_creatable_workspace_post_routes_emit_canonical_asset_created() -> None:
    creatable_models = _creatable_workspace_model_names()
    failures: list[str] = []

    for path in _api_files():
        tree = ast.parse(path.read_text(), filename=str(path))
        rel = path.relative_to(REPO_ROOT).as_posix()
        required_names = REQUIRED_CREATE_FUNCTIONS.get(rel, set())
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef):
                continue
            should_check = (
                (_is_post_route(node) or _is_create_or_copy_function(node))
                and _function_constructs_creatable_workspace(node, creatable_models)
            ) or node.name in required_names
            if not should_check:
                continue
            if LIFECYCLE_HELPER not in _function_calls(node):
                failures.append(f"{rel}:{node.lineno} {node.name}")

    assert not failures, (
        "Every API route/helper that creates a registry-backed creatable workspace "
        f"must call {LIFECYCLE_HELPER} so `asset.*` webhooks cannot be bypassed:\n"
        + "\n".join(failures)
    )


def test_asset_created_is_a_public_webhook_event() -> None:
    values = {option.value for option in WEBHOOK_EVENT_TYPES}

    assert "asset.created" in values
    assert verb_matches_patterns("asset.created", ["asset.*"])


def test_asset_created_is_not_handrolled_outside_lifecycle_helper() -> None:
    failures: list[str] = []
    helper_path = REPO_ROOT / "backend" / "modules" / "assets" / "lifecycle_events.py"

    for path in sorted((REPO_ROOT / "backend").rglob("*.py")):
        if path == helper_path:
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if _call_name(node.func) != "DomainEvent":
                continue
            for keyword in node.keywords:
                if (
                    keyword.arg == "verb"
                    and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value == "asset.created"
                ):
                    rel = path.relative_to(REPO_ROOT)
                    failures.append(f"{rel}:{node.lineno}")

    assert not failures, (
        "`asset.created` must be emitted through "
        f"{LIFECYCLE_HELPER}, not hand-rolled DomainEvent rows:\n" + "\n".join(failures)
    )


@dataclass
class _FakePoster:
    calls: list[dict[str, Any]] = field(default_factory=list)

    def post(
        self,
        url: str,
        *,
        raw_body: bytes,
        json_body: dict[str, Any],
        headers: dict[str, str],
        timeout_seconds: float,
    ) -> PostResult:
        self.calls.append(
            {
                "url": url,
                "raw_body": raw_body,
                "json_body": json_body,
                "headers": headers,
                "timeout_seconds": timeout_seconds,
            }
        )
        return PostResult(status_code=200)


def test_real_workspace_creation_reaches_asset_webhook_receiver(
    admin_client: TestClient,
    db_session: Session,
    admin_user,
    project,
) -> None:
    subscription = WebhookSubscription(
        user_id=admin_user.id,
        project_id=None,
        name="asset-lifecycle-contract",
        url="https://example.com/lodge-webhook",
        secret=encrypt_secret(_SECRET),
        event_patterns=["asset.*"],
        enabled=True,
    )
    db_session.add(subscription)
    db_session.commit()

    create = admin_client.post(
        "/api/network/workspaces",
        json={
            "project_id": str(project.id),
            "name": "Webhook contract workspace",
            "source_type": "entities",
        },
    )
    assert create.status_code == 201, create.text
    workspace_id = uuid.UUID(create.json()["id"])

    poster = _FakePoster()
    result = dispatch_recent_events(db_session, poster=poster)

    assert result.attempted == 1
    assert result.sent == 1
    assert len(poster.calls) == 1
    payload = poster.calls[0]["json_body"]
    assert payload["verb"] == "asset.created"
    assert payload["project_id"] == str(project.id)
    assert payload["asset_kind"] == "network_workspace"
    assert payload["asset_id"] == str(workspace_id)
    assert payload["payload"]["name"] == "Webhook contract workspace"

    delivery = db_session.scalars(
        select(WebhookDelivery).where(
            WebhookDelivery.subscription_id == subscription.id,
            WebhookDelivery.event_id == uuid.UUID(payload["event_id"]),
        )
    ).one()
    assert delivery.sent_at is not None
    assert delivery.last_status_code == 200
