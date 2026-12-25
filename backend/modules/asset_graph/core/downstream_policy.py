"""Downstream scheduling policy carried by materialization events."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from backend.models.events.domain_events import DomainEvent

if TYPE_CHECKING:
    from sqlmodel import Session

DOWNSTREAM_POLICY_KEY: Final = "downstream_policy"
DOWNSTREAM_POLICY_DISABLED: Final = "disabled"
DOWNSTREAM_POLICY_IMMEDIATE: Final = "immediate"
DOWNSTREAM_POLICY_PIPELINE_DEFERRED: Final = "pipeline_deferred"
DOWNSTREAM_POLICY_MANUAL: Final = "manual"
DOWNSTREAM_POLICY_TERMINAL_ONLY: Final = "terminal_only"
DOWNSTREAM_POLICY_EXPLICIT_CHECKPOINT: Final = "explicit_checkpoint"
DOWNSTREAM_POLICIES: Final = frozenset(
    {
        DOWNSTREAM_POLICY_DISABLED,
        DOWNSTREAM_POLICY_IMMEDIATE,
        DOWNSTREAM_POLICY_PIPELINE_DEFERRED,
        DOWNSTREAM_POLICY_MANUAL,
        DOWNSTREAM_POLICY_TERMINAL_ONLY,
        DOWNSTREAM_POLICY_EXPLICIT_CHECKPOINT,
    }
)


def downstream_policy_for_event(event: DomainEvent) -> str:
    """Return the normalized downstream policy for a materialization event."""

    raw = (event.payload or {}).get(DOWNSTREAM_POLICY_KEY)
    if raw is None:
        return DOWNSTREAM_POLICY_IMMEDIATE
    value = str(raw)
    if value in DOWNSTREAM_POLICIES:
        return value
    return DOWNSTREAM_POLICY_MANUAL


def downstream_policy_for_target(
    session: "Session",
    target_asset_key: str,
) -> str:
    """Return the effective dispatch policy for a downstream asset key.

    Asset policy is target-scoped. Event policy still owns the producer
    side: a materialization event marked ``pipeline_deferred`` or
    ``manual`` never dispatches automatically, regardless of this
    target policy. The target policy only decides whether otherwise
    immediate events may schedule this particular asset.
    """

    from sqlmodel import col, select

    from backend.models.assets.materialization_policies import AssetMaterializationPolicy

    row = session.execute(
        select(AssetMaterializationPolicy).where(
            col(AssetMaterializationPolicy.asset_key) == target_asset_key
        )
    ).scalar_one_or_none()
    if row is None:
        return DOWNSTREAM_POLICY_IMMEDIATE
    if not row.enabled:
        return DOWNSTREAM_POLICY_MANUAL
    raw = row.downstream_policy
    if raw is None:
        return DOWNSTREAM_POLICY_IMMEDIATE
    value = str(raw)
    if value in DOWNSTREAM_POLICIES:
        return value
    return DOWNSTREAM_POLICY_MANUAL


def should_dispatch_downstreams(
    event: DomainEvent,
    *,
    session: "Session | None" = None,
    target_asset_key: str | None = None,
) -> bool:
    """True when sensors should immediately schedule downstream assets."""

    if downstream_policy_for_event(event) != DOWNSTREAM_POLICY_IMMEDIATE:
        return False
    if session is None or target_asset_key is None:
        return True
    return downstream_policy_for_target(session, target_asset_key) == DOWNSTREAM_POLICY_IMMEDIATE


__all__ = [
    "DOWNSTREAM_POLICIES",
    "DOWNSTREAM_POLICY_DISABLED",
    "DOWNSTREAM_POLICY_EXPLICIT_CHECKPOINT",
    "DOWNSTREAM_POLICY_IMMEDIATE",
    "DOWNSTREAM_POLICY_KEY",
    "DOWNSTREAM_POLICY_MANUAL",
    "DOWNSTREAM_POLICY_PIPELINE_DEFERRED",
    "DOWNSTREAM_POLICY_TERMINAL_ONLY",
    "downstream_policy_for_target",
    "downstream_policy_for_event",
    "should_dispatch_downstreams",
]
