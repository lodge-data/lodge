"""Cron triggers fire at the operator's local wall-clock time.

The dispatch loop evaluates a cron expression in the trigger's stored
timezone (defaulting to UTC), so "9am" means 9am local - including across
a DST boundary - and a bad/legacy zone falls back to UTC instead of
breaking the whole sweep.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.models.pipelines import (
    ManagedPipelineTrigger,
    ManagedPipelineTriggerSpec,
    ManagedPipelineTriggerType,
)
from backend.modules.managed_pipelines.dispatch.trigger_helpers import _next_fire_at
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.validation.triggers import validate_trigger_config

pytestmark = pytest.mark.unit


def _cron_trigger(schedule: str, tz: str | None) -> ManagedPipelineTrigger:
    config: dict[str, object] = {"schedule": schedule}
    if tz is not None:
        config["timezone"] = tz
    return ManagedPipelineTrigger(
        trigger_type=ManagedPipelineTriggerType.CRON.value,
        trigger_key="daily",
        config=config,
    )


def test_cron_fires_at_local_time_summer() -> None:
    # 9am Chicago in July (CDT, UTC-5) = 14:00 UTC.
    trigger = _cron_trigger("0 9 * * *", "America/Chicago")
    now = datetime(2026, 7, 1, 6, 0, tzinfo=timezone.utc)
    assert _next_fire_at(trigger, now) == datetime(2026, 7, 1, 14, 0, tzinfo=timezone.utc)


def test_cron_fires_at_local_time_across_dst() -> None:
    # Same wall-clock schedule, January (CST, UTC-6) = 15:00 UTC. Proves the
    # offset tracks DST rather than being baked in at save time.
    trigger = _cron_trigger("0 9 * * *", "America/Chicago")
    now = datetime(2026, 1, 1, 6, 0, tzinfo=timezone.utc)
    assert _next_fire_at(trigger, now) == datetime(2026, 1, 1, 15, 0, tzinfo=timezone.utc)


def test_cron_rolls_to_next_day_when_todays_local_time_passed() -> None:
    trigger = _cron_trigger("0 9 * * *", "America/Chicago")
    # 16:00 UTC = 11:00 CDT, already past 9am local -> tomorrow 9am CDT.
    now = datetime(2026, 7, 1, 16, 0, tzinfo=timezone.utc)
    assert _next_fire_at(trigger, now) == datetime(2026, 7, 2, 14, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("tz", [None, "", "UTC"])
def test_cron_defaults_to_utc(tz: str | None) -> None:
    trigger = _cron_trigger("0 9 * * *", tz)
    now = datetime(2026, 7, 1, 6, 0, tzinfo=timezone.utc)
    assert _next_fire_at(trigger, now) == datetime(2026, 7, 1, 9, 0, tzinfo=timezone.utc)


def test_cron_unknown_timezone_falls_back_to_utc_not_crash() -> None:
    # Legacy freeform "CST" is not an IANA zone; the sweep must not raise.
    trigger = _cron_trigger("0 9 * * *", "CST")
    now = datetime(2026, 7, 1, 6, 0, tzinfo=timezone.utc)
    assert _next_fire_at(trigger, now) == datetime(2026, 7, 1, 9, 0, tzinfo=timezone.utc)


def test_cron_next_fire_is_timezone_aware_utc() -> None:
    trigger = _cron_trigger("0 9 * * *", "America/Chicago")
    result = _next_fire_at(trigger, datetime(2026, 7, 1, 6, 0, tzinfo=timezone.utc))
    assert result is not None and result.tzinfo == timezone.utc


def _cron_spec(tz: str) -> ManagedPipelineTriggerSpec:
    # The cron validation path touches neither session nor project.
    return ManagedPipelineTriggerSpec(
        trigger_type="cron",
        trigger_key="daily",
        config={"schedule": "0 9 * * *", "timezone": tz},
        enabled=True,
    )


def test_save_rejects_non_iana_timezone() -> None:
    with pytest.raises(ManagedPipelineValidationError, match="valid IANA timezone"):
        validate_trigger_config(None, None, _cron_spec("CST"), set())


def test_save_accepts_valid_iana_timezone() -> None:
    validate_trigger_config(None, None, _cron_spec("America/Chicago"), set())


def test_initial_fire_uses_local_time_not_just_subsequent_fires() -> None:
    # The FIRST fire is seeded by definitions.service._initial_next_fire_at,
    # a separate path from the dispatch loop's _next_fire_at. Both must place
    # the fire at local time, or a 9am-local schedule runs at 9am UTC once
    # before the second fire corrects it.
    from backend.modules.managed_pipelines.definitions.service import (
        _initial_next_fire_at,
    )

    spec = _cron_spec("America/Chicago")
    now = datetime(2026, 7, 1, 6, 0, tzinfo=timezone.utc)
    assert _initial_next_fire_at(spec, now) == datetime(
        2026, 7, 1, 14, 0, tzinfo=timezone.utc
    )


def test_initial_fire_defaults_to_utc() -> None:
    from backend.modules.managed_pipelines.definitions.service import (
        _initial_next_fire_at,
    )

    spec = _cron_spec("UTC")
    now = datetime(2026, 7, 1, 6, 0, tzinfo=timezone.utc)
    assert _initial_next_fire_at(spec, now) == datetime(
        2026, 7, 1, 9, 0, tzinfo=timezone.utc
    )
