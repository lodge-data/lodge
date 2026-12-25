"""Recover worker slots only from authoritative Azure execution state."""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime
from functools import lru_cache
from urllib.parse import quote

import httpx
from azure.identity import ManagedIdentityCredential
from sqlmodel import Session

from backend.config import settings
from backend.modules.metering.worker_slot_recovery import next_worker_slot, release_owner_slots

logger = logging.getLogger(__name__)
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.()-]{0,89}$")
_TERMINAL = {"Succeeded", "Failed", "Stopped"}


@lru_cache(maxsize=1)
def _credential() -> ManagedIdentityCredential:
    return ManagedIdentityCredential(connection_timeout=2, read_timeout=2, retry_total=0)


def _resource_id(owner: dict[str, str]) -> str | None:
    """Construct an ARM path only for a configured worker job and execution."""
    try:
        subscription = str(uuid.UUID(settings.worker_recovery_azure_subscription_id))
    except ValueError:
        return None
    group = settings.worker_recovery_azure_resource_group
    job, execution = owner.get("job", ""), owner.get("execution", "")
    allowed = {name.strip() for name in settings.worker_recovery_azure_jobs.split(",")}
    if (
        owner.get("provider") != "azure_container_apps"
        or not all(isinstance(value, str) for value in (group, job, execution))
        or job not in allowed
        or not all(_NAME.fullmatch(value) for value in (group, job, execution))
    ):
        return None
    return (
        f"/subscriptions/{subscription}/resourceGroups/{quote(group, safe='')}"
        f"/providers/Microsoft.App/jobs/{quote(job, safe='')}/executions/"
        f"{quote(execution, safe='')}"
    )


def _terminal_status(resource_id: str) -> str | None:
    """Return a terminal state only for the exact requested execution."""
    token = _credential().get_token("https://management.azure.com/.default").token
    response = httpx.get(
        f"https://management.azure.com{resource_id}",
        params={"api-version": "2025-01-01"},
        headers={"Authorization": f"Bearer {token}"},
        timeout=3.0,
        follow_redirects=False,
        trust_env=False,
    )
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or str(result.get("id", "")).lower() != resource_id.lower():
        return None
    properties = result.get("properties")
    status = properties.get("status") if isinstance(properties, dict) else None
    return status if isinstance(status, str) and status in _TERMINAL else None


def recover_one_worker_slot(session: Session) -> int:
    """Check one execution per tick without waiting for a worker queue slot."""
    if not settings.worker_recovery_azure_jobs:
        return 0
    candidate = next_worker_slot(session, "azure_container_apps")
    if candidate is None:
        return 0
    admission_id, _tenant_id, owner = candidate
    resource_id = _resource_id(owner) if isinstance(owner, dict) else None
    if resource_id is None:
        logger.error("Worker admission %s has an unapproved Azure execution identity", admission_id)
        return 0
    assert isinstance(owner, dict)
    try:
        status = _terminal_status(resource_id)
    except Exception:
        # Azure failure, including a permission denial, never proves termination.
        logger.exception("Could not verify Azure execution for worker admission %s", admission_id)
        return 0
    if status is None:
        return 0
    return release_owner_slots(
        session,
        owner,
        evidence=f"Azure execution {resource_id} was {status} at {datetime.now(UTC).isoformat()}",
    )
