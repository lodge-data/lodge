"""Analytics carry ids, counts, codes, durations and flags; never customer data.

Lodge's enterprise customers must never find their names, documents, chats,
keys or records in PostHog. These contracts pin the three properties that
guarantee it:

* the allowlist itself names no content-bearing property and admits no
  free-text value;
* every event the server client sends passes the allowlist, so a property it
  does not name drops the whole event, and exception messages never leave;
* every capture in the backend goes through the analytics module, and every
  typed emitter produces only allowlisted events.
"""

from __future__ import annotations

import inspect
import re
import uuid
from pathlib import Path
from typing import Any

import pytest

from backend.modules.analytics import client, events, referral_events
from backend.modules.analytics.properties import (
    ALLOWED_EVENTS,
    ALLOWED_PROPERTIES,
    AnalyticsPropertyError,
    Kind,
    clean_value,
    scrub_message,
)
from backend.tests.support.analytics import RecordedAnalytics

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parents[4]
_TENANT = uuid.UUID("20000000-0000-4000-8000-000000000001")
_USER = uuid.UUID("30000000-0000-4000-8000-000000000001")
#: A customer record whose values must never reach PostHog.
_RECORD = {"name": "Acme Corp", "owner": "alex@northstar.example"}

#: Words that name content, identity or secrets. No allowlisted property may
#: contain one, whatever kind it claims.
_CONTENT_WORDS = (
    "name",
    "email",
    "title",
    "content",
    "text",
    "body",
    "message",
    "query",
    "prompt",
    "key",
    "token",
    "secret",
    "password",
    "url",
    "path",
    "company",
    "address",
    "phone",
    "description",
    "payload",
    "value",
)


def test_allowlist_names_no_content_bearing_property() -> None:
    offenders = [
        key for key in ALLOWED_PROPERTIES if any(word in key.split("_") for word in _CONTENT_WORDS)
    ]
    assert offenders == []


def test_allowlist_kinds_admit_no_free_text() -> None:
    assert set(ALLOWED_PROPERTIES.values()) <= set(Kind)
    for key, kind in ALLOWED_PROPERTIES.items():
        for value in ("Acme Corp", "alex@northstar.example", "a" * 65, "drop table; --"):
            with pytest.raises(AnalyticsPropertyError):
                clean_value(key, value)
        if kind is Kind.ID:
            assert clean_value(key, _TENANT) == str(_TENANT)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("tenant_id", "not-a-uuid"),
        ("item_count", -1),
        ("item_count", True),
        ("duration_ms", "12"),
        ("will_retry", 1),
        ("route", "/api/search?q=acme"),
        ("reason", "ai not configured"),
        ("display_name", "Alex"),
    ],
)
def test_clean_value_refuses_wrong_shapes(key: str, value: Any) -> None:
    with pytest.raises(AnalyticsPropertyError):
        clean_value(key, value)


def test_unknown_event_or_property_is_refused() -> None:
    message = {"event": "workspace_provisioned", "distinct_id": str(_USER), "properties": {}}
    assert scrub_message(message)["properties"] == {}
    with pytest.raises(AnalyticsPropertyError):
        scrub_message({**message, "event": "document_opened"})
    with pytest.raises(AnalyticsPropertyError):
        scrub_message({**message, "properties": {"entity_name": "Acme"}})
    with pytest.raises(AnalyticsPropertyError):
        scrub_message({**message, "distinct_id": "alex@northstar.example"})
    with pytest.raises(AnalyticsPropertyError):
        scrub_message({**message, "properties": {"$current_url": "https://x/search?q=acme"}})


def test_client_drops_a_non_allowlisted_event(recorded_analytics: RecordedAnalytics) -> None:
    raw = client.get_client()
    raw.capture("workspace_provisioned", distinct_id=str(_USER), properties={"email": "a@b.co"})
    raw.capture("api_error", distinct_id=str(_USER), properties={"status_code": 500})
    assert [message["event"] for message in recorded_analytics] == ["api_error"]


def test_sdk_system_properties_from_a_linux_host_pass() -> None:
    # The posthog SDK adds these on Linux (prod), not on macOS dev machines,
    # so a client test on a laptop never sees $os_distro.
    sdk_properties = {
        "$lib": "posthog-python",
        "$lib_version": "7.86.4",
        "$lib_feature": "capture",
        "$os": "Linux",
        "$os_version": "7.0.0",
        "$os_distro": "Debian",
        "$python_runtime": "CPython",
        "$python_version": "3.12.12",
        "$is_server": True,
        "$geoip_disable": True,
        "$process_person_profile": False,
    }

    cleaned = scrub_message(
        {
            "event": "api_error",
            "distinct_id": str(_USER),
            "properties": {**sdk_properties, "status_code": 500},
        }
    )

    assert cleaned["properties"]["status_code"] == 500
    assert cleaned["properties"]["$os_distro"] == sdk_properties["$os_distro"]


def test_exception_messages_never_leave(recorded_analytics: RecordedAnalytics) -> None:
    # Built from data, as in production: frames carry Lodge's source lines
    # (and a few around them), so the record lives far from the raise.
    try:
        raise ValueError(f"entity {_RECORD['name']} for {_RECORD['owner']}")
    except ValueError as exc:
        client.capture_exception(exc, tenant_id=_TENANT, properties={"route": "/api/x"})

    (message,) = recorded_analytics.named("$exception")
    sent = repr(message)
    assert "Acme" not in sent and "northstar" not in sent
    (exception,) = message["properties"]["$exception_list"]
    assert exception["type"] == "ValueError"
    assert exception["value"] == "<redacted>"
    assert message["properties"]["$groups"] == {"tenant": str(_TENANT)}


def _argument(name: str, annotation: Any) -> Any:
    text = str(annotation)
    if name == "session":
        return None
    if name == "anonymous_id":
        return str(uuid.uuid4())
    if "UUID" in text:
        return _USER if name == "user_id" else uuid.uuid4() if name != "tenant_id" else _TENANT
    if "bool" in text:
        return True
    if "int" in text:
        return 3
    if name == "route":
        return "/api/projects/{project_id}"
    return "openai" if name == "provider" else "code_value"


#: Every module of typed emitters.
_EMITTER_MODULES = (events, referral_events)


def _emitters() -> list[tuple[str, Any]]:
    return [
        (name, function)
        for module in _EMITTER_MODULES
        for name, function in inspect.getmembers(module, inspect.isfunction)
        if function.__module__ == module.__name__
        and not name.startswith("_")
        and name not in {"signup_visitor_id"}
    ]


def test_every_emitter_sends_only_allowlisted_events(
    recorded_analytics: RecordedAnalytics, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events, "claim_milestone", lambda **_kwargs: True)
    for name, function in _emitters():
        parameters = inspect.signature(function).parameters
        kwargs = {
            key: _argument(key, parameter.annotation) for key, parameter in parameters.items()
        }
        before = len(recorded_analytics)
        function(**kwargs)
        assert len(recorded_analytics) > before, f"{name} sent nothing"

    sent = {message["event"] for message in recorded_analytics}
    assert ALLOWED_EVENTS <= sent, f"events without an emitter: {ALLOWED_EVENTS - sent}"
    assert sent <= ALLOWED_EVENTS | {"$create_alias", "$groupidentify"}


_CAPTURE_CALL = re.compile(r"\.(capture|capture_exception|alias|group_identify|identify)\(")


def test_all_backend_captures_go_through_the_analytics_module() -> None:
    """A direct posthog call elsewhere would skip the typed emitters."""

    backend = _REPO / "backend"
    offenders = []
    for path in backend.rglob("*.py"):
        relative = path.relative_to(_REPO).as_posix()
        if relative.startswith(("backend/modules/analytics/", "backend/tests/")):
            continue
        source = path.read_text(encoding="utf-8")
        if "posthog" in source.lower() and _CAPTURE_CALL.search(source):
            offenders.append(relative)
    assert offenders == []
