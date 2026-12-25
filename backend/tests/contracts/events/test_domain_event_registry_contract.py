"""Domain-event registry drift guards.

DomainEvent verbs are cross-cutting product contracts. Webhooks, activity,
notifications, search, asset graph sensors, and admin diagnostics all consume
the same stream, so emitted verbs must be registered in one place instead of
being invented inside route handlers.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from backend.api.webhook_subscriptions.event_types import (
    WEBHOOK_EVENT_TYPES,
    WEBHOOK_PATTERN_SUGGESTIONS,
)
from backend.modules.api_keys.service_types import (
    ISSUED_VERB,
    REVOKED_VERB,
    ROTATED_VERB,
    ROTATION_FINALIZED_VERB,
)
from backend.modules.comments.mentions import MENTION_VERB
from backend.modules.events.registry import (
    DOMAIN_EVENT_REGISTRY,
    DOMAIN_EVENT_SPECS,
    DomainEventSpec,
    registered_event_verbs,
    webhook_event_specs,
)
from backend.modules.glossary.review import _VERBS as GLOSSARY_REVIEW_VERBS
from backend.modules.ontology.identity_resolution.runs.run_events import (
    RESOLUTION_RUN_CANCELLED_EVENT,
    RESOLUTION_RUN_COMPLETED_EVENT,
    RESOLUTION_RUN_FAILED_EVENT,
)
from backend.modules.ontology.identity_resolution.types import (
    ENTITY_GRAPH_REVISION_ACTIVATED_EVENT,
    IDENTITY_NAMESPACE_CHANGED_EVENT,
)
from backend.modules.ontology.status import (
    ONTOLOGY_EVENT_CONTRACT_INCOMPLETE,
    ONTOLOGY_EVENT_RELATIONSHIPS_BLOCKED,
    ONTOLOGY_EVENT_RESOLUTION_NEEDS_REVIEW,
)
from backend.modules.saved_searches.alerts import ALERT_VERB
from backend.modules.webhooks.service import verb_matches_patterns

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
PRODUCTION_EVENT_ROOTS = (
    REPO_ROOT / "backend" / "api",
    REPO_ROOT / "backend" / "core",
    REPO_ROOT / "backend" / "modules",
    REPO_ROOT / "backend" / "workers",
)
EVENT_BUS_PATH = REPO_ROOT / "backend" / "modules" / "events" / "bus.py"


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _literal_domain_event_verbs() -> list[tuple[str, Path, int]]:
    verbs: list[tuple[str, Path, int]] = []
    for root in PRODUCTION_EVENT_ROOTS:
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            tree = ast.parse(path.read_text(), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if _call_name(node.func) != "DomainEvent":
                    continue
                for keyword in node.keywords:
                    if keyword.arg != "verb":
                        continue
                    if isinstance(keyword.value, ast.Constant) and isinstance(
                        keyword.value.value, str
                    ):
                        verbs.append((keyword.value.value, path, node.lineno))
    return verbs


def _direct_domain_event_constructors() -> list[tuple[Path, int]]:
    constructors: list[tuple[Path, int]] = []
    for root in PRODUCTION_EVENT_ROOTS:
        for path in sorted(root.rglob("*.py")):
            if path == EVENT_BUS_PATH or "__pycache__" in path.parts:
                continue
            tree = ast.parse(path.read_text(), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and _call_name(node.func) == "DomainEvent":
                    constructors.append((path, node.lineno))
    return constructors


def _registered_variable_verbs() -> set[str]:
    return {
        ALERT_VERB,
        ENTITY_GRAPH_REVISION_ACTIVATED_EVENT,
        IDENTITY_NAMESPACE_CHANGED_EVENT,
        ISSUED_VERB,
        MENTION_VERB,
        ONTOLOGY_EVENT_CONTRACT_INCOMPLETE,
        ONTOLOGY_EVENT_RELATIONSHIPS_BLOCKED,
        ONTOLOGY_EVENT_RESOLUTION_NEEDS_REVIEW,
        RESOLUTION_RUN_CANCELLED_EVENT,
        RESOLUTION_RUN_COMPLETED_EVENT,
        RESOLUTION_RUN_FAILED_EVENT,
        REVOKED_VERB,
        ROTATED_VERB,
        ROTATION_FINALIZED_VERB,
        "asset.share.granted",
        "asset.share.revoked",
        "asset.share.role_changed",
        "datatable.materialized",
        "document.chunks.materialized",
        "realtime.connection.disconnect",
        "realtime.connection.join",
        "realtime.document.store_failed",
        "tenant.created",
        "tenant.deleted",
        "tenant.restored",
        "tenant.share.granted",
        "tenant.share.revoked",
        "tenant.suspended",
        "tenant.updated",
        "glossary.term.proposed",
        *set(GLOSSARY_REVIEW_VERBS.values()),
    }


def test_domain_event_registry_has_unique_verbs() -> None:
    verbs = [spec.verb for spec in DOMAIN_EVENT_SPECS]

    assert len(verbs) == len(set(verbs))
    assert set(verbs) == set(DOMAIN_EVENT_REGISTRY)


def test_every_literal_domain_event_verb_is_registered() -> None:
    registered = registered_event_verbs()
    failures = [
        f"{path.relative_to(REPO_ROOT)}:{line} {verb}"
        for verb, path, line in _literal_domain_event_verbs()
        if verb not in registered
    ]

    assert not failures, (
        "Every literal DomainEvent verb in production code must be registered in "
        "backend.modules.events.registry:\n" + "\n".join(failures)
    )


def test_domain_events_are_constructed_through_event_helpers() -> None:
    failures = [
        f"{path.relative_to(REPO_ROOT)}:{line}"
        for path, line in _direct_domain_event_constructors()
    ]

    assert not failures, (
        "Production code must construct DomainEvent rows through "
        "backend.modules.events helpers so emitted verbs are registry-validated:\n"
        + "\n".join(failures)
    )


def test_known_variable_domain_event_verbs_are_registered() -> None:
    missing = sorted(_registered_variable_verbs() - registered_event_verbs())

    assert not missing


def test_deprecated_domain_event_specs_point_to_registered_canonical_verbs() -> None:
    failures = [
        spec.verb for spec in DOMAIN_EVENT_SPECS if spec.deprecated and not spec.canonical_verb
    ]
    missing_targets = [
        f"{spec.verb} -> {spec.canonical_verb}"
        for spec in DOMAIN_EVENT_SPECS
        if spec.canonical_verb and spec.canonical_verb not in DOMAIN_EVENT_REGISTRY
    ]

    assert not failures
    assert not missing_targets


def test_webhook_event_catalog_is_generated_from_registry() -> None:
    registry_values = [spec.verb for spec in webhook_event_specs()]
    api_values = [option.value for option in WEBHOOK_EVENT_TYPES]

    assert api_values == registry_values


def test_webhook_pattern_suggestions_match_registered_webhook_events() -> None:
    webhook_values = [option.value for option in WEBHOOK_EVENT_TYPES]
    failures = [
        option.value
        for option in WEBHOOK_PATTERN_SUGGESTIONS
        if not any(verb_matches_patterns(verb, [option.value]) for verb in webhook_values)
    ]

    assert not failures


def test_document_workspace_create_is_legacy_asset_created_alias() -> None:
    spec: DomainEventSpec = DOMAIN_EVENT_REGISTRY["document_workspace.create"]

    assert spec.deprecated
    assert spec.canonical_verb == "asset.created"
