"""Public-app building blocks: admission lanes, link tokens, uploaded content, disclosure."""

from __future__ import annotations

import time
import uuid

import pytest

from backend.core.middleware.resource_metering import api_key_lanes
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.policy import ResourcePolicy
from backend.modules.metering.request_admission import RequestAdmission, _PolicyEntry
from backend.modules.permissions.data_access.record_admission import required_operations
from backend.modules.permissions.disclosure import public_disclosure
from backend.modules.public_apps.content import (
    MAX_BUNDLE_BYTES,
    InvalidPublicAppContent,
    stored_default_appearance,
    stored_theme_mode,
    validate_content,
    validate_theme,
)
from backend.modules.public_apps.tokens import (
    derive_token,
    digests_match,
    token_digest,
    well_formed,
)


class _Policies(RequestAdmission):
    """Admission with a fixed tenant policy and no database."""

    def __init__(self, policy: ResourcePolicy | None) -> None:
        super().__init__()
        self._fixed = policy

    def _load_policy(self, tenant_id, factory):  # type: ignore[override]
        return _PolicyEntry(self._fixed, True, False, time.monotonic())


def _no_reservation() -> list:
    return []


_TENANT = uuid.uuid4()


async def _admit(admission: RequestAdmission, lanes=None):
    return await admission.admit(
        _TENANT,
        enforce=True,
        factory=lambda: None,
        reserve_exact=_no_reservation,
        lanes=lanes,
    )


async def test_a_lane_replaces_the_tenant_ceiling(monkeypatch) -> None:
    admission = _Policies(ResourcePolicy(max_concurrent_requests=1))
    monkeypatch.setattr(admission.guard, "check", _never_near_limit)
    staff = await _admit(admission)
    assert staff is not None and [lease.scope for lease in staff.leases]
    # The tenant's single slot is taken; a request in its own lane still runs.
    lane = await _admit(admission, lanes=lambda _policy: [("pub:a", 2)])
    assert [lease.scope for lease in lane.leases] == ["pub:a"]
    with pytest.raises(AdmissionRefused):
        await _admit(admission)
    await admission.finish([staff, lane], 0)
    again = await _admit(admission)
    assert again is not None and again.leases


async def test_a_lane_counts_against_the_tenants_allowances(monkeypatch) -> None:
    admission = _Policies(ResourcePolicy(max_concurrent_requests=1))
    monkeypatch.setattr(admission.guard, "check", _never_near_limit)
    admitted = await _admit(admission, lanes=lambda _policy: [("pub:a", 2)])
    assert admitted.counted_in_memory


async def test_hold_takes_slots_without_a_tenant() -> None:
    admission = RequestAdmission()
    first = await admission.hold([("pub:b", 1)])
    with pytest.raises(AdmissionRefused):
        await admission.hold([("pub:b", 1)])
    await admission.finish([first], 0)
    assert (await admission.hold([("pub:b", 1)])).leases


async def _never_near_limit(*_args, **_kwargs) -> bool:
    return False


def test_api_key_lane_prefers_the_key_then_the_plan_then_the_tenant_ceiling() -> None:
    key = uuid.uuid4()
    plan = ResourcePolicy(max_concurrent_requests=50, max_concurrent_requests_per_api_key=8)
    assert api_key_lanes(key, 3)(plan) == [(f"key:{key}", 3)]
    assert api_key_lanes(key, None)(plan) == [(f"key:{key}", 8)]
    assert api_key_lanes(key, None)(ResourcePolicy(max_concurrent_requests=50)) == [
        (f"key:{key}", 50)
    ]
    assert api_key_lanes(key, None)(None) == [(f"key:{key}", None)]
    assert api_key_lanes(key, 4)(None) == [(f"key:{key}", 4)]


def test_link_tokens_are_derived_well_formed_and_verified_by_digest() -> None:
    publication = uuid.uuid4()
    token = derive_token(publication, "nonce")
    assert well_formed(token) and token.startswith("exapp_") and len(token) == 54
    assert derive_token(publication, "nonce") == token
    assert derive_token(publication, "other") != token
    assert digests_match(token_digest(token), token)
    assert not digests_match(token_digest(token), derive_token(uuid.uuid4(), "nonce"))
    for bad in ("", "exapp_", token.upper(), token + "0", "exemb_" + token[6:], "x" * 5000):
        assert not well_formed(bad)


def test_content_is_bounded_and_must_be_javascript() -> None:
    theme = {"mode": "dark", "tone": "warm", "tokens": {"--radius": "0.625rem"}}
    content = validate_content(javascript="export default 1;", css="", theme=theme)
    assert content.javascript == b"export default 1;"
    assert content.theme == theme
    with pytest.raises(InvalidPublicAppContent):
        validate_content(javascript="  ", css="", theme=theme)
    with pytest.raises(InvalidPublicAppContent):
        validate_content(javascript=" <!doctype html>", css="", theme=theme)
    with pytest.raises(InvalidPublicAppContent):
        validate_content(javascript="a" * MAX_BUNDLE_BYTES, css="b", theme=theme)


@pytest.mark.parametrize(
    "theme",
    [
        None,
        {"mode": "light", "extra": 1},
        {"mode": "light", "tone": "loud"},
        {"mode": "light", "tokens": {"--a": 1}},
        {"mode": "light", "tokens": {"--a": "x</style>"}},
        {"mode": "light", "tokens": {"--a": "@import 'x'"}},
        {"mode": "light", "tokens": {f"--t{i}": "1" for i in range(65)}},
        {"tone": "neutral"},
        {"mode": "auto"},
        {"mode": "System"},
        {"mode": ["system"]},
        {"mode": "system", "tone": "loud"},
        {"mode": "system", "tone": ["warm"]},
        {"mode": "system", "tokens": {"--primary": "#cc9f53"}},
        {"mode": "system", "tokens": []},
        {"mode": "system", "default_appearance": "auto"},
        {"mode": "system", "default_appearance": "Dark"},
        {"mode": "system", "default_appearance": ["dark"]},
        {"mode": "system", "default_appearance": None},
        # A pinned theme already decides light or dark; a second answer is refused.
        {"mode": "light", "default_appearance": "dark"},
        {"mode": "dark", "default_appearance": "light"},
        {"mode": "dark", "default_appearance": "dark"},
    ],
)
def test_unsafe_themes_are_refused(theme) -> None:
    with pytest.raises(InvalidPublicAppContent):
        validate_theme(theme)


def test_system_theme_follows_the_viewer_without_fixed_colors() -> None:
    assert validate_theme({"mode": "system"}) == {
        "mode": "system",
        "tone": "neutral",
        "tokens": {},
        "default_appearance": "system",
    }
    assert validate_theme({"mode": "system", "tone": "warm", "tokens": {}}) == {
        "mode": "system",
        "tone": "warm",
        "tokens": {},
        "default_appearance": "system",
    }


@pytest.mark.parametrize("default", ["system", "light", "dark"])
def test_a_system_theme_keeps_the_publishers_default_appearance(default: str) -> None:
    theme = validate_theme({"mode": "system", "default_appearance": default})

    assert theme["mode"] == "system"
    assert theme["default_appearance"] == default
    assert stored_theme_mode(theme) == "system"
    assert stored_default_appearance(theme) == default


def test_pinned_themes_stored_before_system_mode_stay_valid() -> None:
    stored = {"mode": "dark", "tone": "neutral", "tokens": {"--primary": "oklch(0.7 0.1 80)"}}
    assert validate_theme(stored) == stored
    # A pinned theme stores no default appearance, even when one is sent as system.
    assert validate_theme({"mode": "light", "default_appearance": "system"}) == {
        "mode": "light",
        "tone": "neutral",
        "tokens": {},
    }


def test_stored_themes_without_a_default_follow_the_device() -> None:
    # Publications stored before the default existed have no such field.
    assert stored_default_appearance({"mode": "system", "tone": "neutral", "tokens": {}}) == (
        "system"
    )
    assert stored_default_appearance({}) == "system"
    assert stored_theme_mode({}) == "system"
    assert stored_default_appearance({"mode": "dark", "tone": "neutral", "tokens": {}}) == (
        "system"
    )
    assert stored_default_appearance({"mode": "system", "default_appearance": "sepia"}) == (
        "system"
    )


def test_public_disclosure_also_requires_embed() -> None:
    assert required_operations("read") == ()
    assert required_operations("aggregate") == ("aggregate",)
    with public_disclosure():
        assert required_operations("read") == ("embed",)
        assert required_operations("aggregate") == ("aggregate", "embed")
        assert required_operations("embed") == ("embed",)
    assert required_operations("read") == ()
