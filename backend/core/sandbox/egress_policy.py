"""Project-level egress allowlist.

Separate from :mod:`backend.core.sandbox.egress` so the policy core stays
free of database imports and testable without one. The allowlist is the
*only* authority for unattended runs, so it is read fresh per execution
rather than cached: an operator removing a host must take effect on the
next scheduled run, not whenever a worker happens to restart.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Callable

logger = logging.getLogger(__name__)


def project_egress_allowlist(
    session_factory: Callable[[], Any],
    project_id: uuid.UUID,
) -> frozenset[str]:
    """Hosts this project may reach without asking anyone.

    Returns an empty set when the project has none configured, when the
    value is the wrong shape, or when the lookup fails. Empty means
    "prompt the operator" for an attended run and "refuse" for an
    unattended one -- both safe readings of "we could not establish that
    this host was allowed".
    """
    from backend.models.projects.projects import Project

    try:
        with session_factory() as session:
            project = session.get(Project, project_id)
            if project is None:
                return frozenset()
            raw = project.egress_allowed_hosts
    except Exception:
        logger.exception("egress allowlist lookup failed for project %s", project_id)
        return frozenset()

    if not isinstance(raw, (list, tuple, set, frozenset)):
        return frozenset()
    return frozenset(
        host.strip().lower().rstrip(".") for host in raw if isinstance(host, str) and host.strip()
    )


def set_project_egress_allowlist(
    session_factory: Callable[[], Any],
    project_id: uuid.UUID,
    hosts: list[str],
) -> frozenset[str]:
    """Replace the project's allowlist, returning what was stored.

    Deliberately a replace rather than an append, and deliberately not
    written by the approval flow. An operator approving a host for one
    chat is answering "may this run read that page", not "may every
    future scheduled job reach it unattended" -- promoting one to the
    other silently would widen the only authority unattended runs have.
    """
    from backend.models.projects.projects import Project

    cleaned = sorted(
        {
            host.strip().lower().rstrip(".")
            for host in hosts
            if isinstance(host, str) and host.strip()
        }
    )
    with session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise ValueError(f"project {project_id} not found")
        project.egress_allowed_hosts = cleaned
        session.add(project)
        session.commit()
    return frozenset(cleaned)
