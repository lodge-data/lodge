"""Scheduled matcher that wakes goals parked on background work.

Nothing in this codebase subscribes to the in-process event bus; every
consumer polls ``domain_events`` on a scheduled tick, the same way the
notification dispatcher does. This task matches events and persisted states
against what each waiting goal is waiting for, and makes the goals claimable
again so the existing
agent-goal lane re-invokes them on its next 60-second tick.

It also rescues goals whose event never arrives. A wait with no deadline is
the ``blocked`` failure over again, where only a human can revive the goal.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.agent.goal_wait import sweep_goal_waits

logger = logging.getLogger(__name__)


def run_scheduled_agent_goal_waits(session: Session) -> None:
    stats = sweep_goal_waits(session)
    if stats.waiting_scanned == 0:
        return
    logger.info(
        "Agent goal waits: waiting=%d woken_by_event=%d woken_by_state=%d woken_by_deadline=%d",
        stats.waiting_scanned,
        stats.woken_by_event,
        stats.woken_by_state,
        stats.woken_by_deadline,
    )


__all__ = ["run_scheduled_agent_goal_waits"]
