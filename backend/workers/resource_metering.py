"""Meter worker attempts and defer new work when tenant capacity is exhausted."""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import dramatiq
from dramatiq.middleware import SkipMessage

from backend.config import settings
from backend.core.db.session import get_control_session
from backend.core.ops.worker_owner_lock import holds_owner_lock
from backend.modules.metering.admission import AdmissionRefused, settle
from backend.modules.metering.compute_units import worker_compute_ms
from backend.modules.metering.policy import HARD_PLAN_LIMITS, TRIAL_LIMIT_REACHED
from backend.modules.metering.resources import (
    SERVING_ACTORS,
    SERVING_JOB_KIND,
    WORKER_ATTEMPT_QUANTITIES,
    admit_scoped_resources,
)
from backend.modules.metering.write_gate import BILLING_BLOCKS, free_resource

logger = logging.getLogger(__name__)

# Deleting an existing deployment reduces spend and must remain available
# after exhaustion, like metered storage deletion. Admission and settlement
# still record its actual work; this never admits provisioning or inference.
CLEANUP_ACTORS = frozenset({"stop_model_deployment"})


#: What a Free (or Growth trial) organization's job waits for once one of its
#: allowances is used up.
FREE_WAIT_LABEL = "Waiting for an upgrade"
_FREE_WAIT_MESSAGES: dict[str, str] = {
    "compute": (
        "Your free workspace used this month's computing time. "
        "Upgrade in Billing & Usage and this import resumes, "
        "or it resumes with next month's allowance."
    ),
    "storage": (
        "Your free workspace is out of storage. "
        "Upgrade in Billing & Usage, or delete files you no longer need, and this import resumes."
    ),
    "egress": (
        "Your free workspace used this month's data transfer. "
        "Upgrade in Billing & Usage and this import resumes, "
        "or it resumes with next month's allowance."
    ),
}


_TRIAL_WAIT_MESSAGES: dict[str, str] = {
    "compute": (
        "Your Growth trial used this month's computing time. "
        "Choose a plan in Billing & Usage and this import resumes, "
        "or it resumes with next month's allowance."
    ),
    "storage": (
        "Your Growth trial is out of storage. Choose a plan in Billing & Usage, "
        "or delete files you no longer need, and this import resumes."
    ),
    "egress": (
        "Your Growth trial used this month's data transfer. "
        "Choose a plan in Billing & Usage and this import resumes, "
        "or it resumes with next month's allowance."
    ),
}


def free_wait_message(metric: str, *, trial: bool = False) -> str:
    """Why a Free (or Growth trial) organization's import waits, and what lets it resume."""
    messages = _TRIAL_WAIT_MESSAGES if trial else _FREE_WAIT_MESSAGES
    return messages.get(free_resource(metric), messages["compute"])


def admission_kind(actor_name: str) -> str:
    return SERVING_JOB_KIND if actor_name in SERVING_ACTORS else "job"


def azure_execution_owner() -> dict[str, str] | None:
    """Identify the Azure Job execution that contains this worker, when supplied by Azure."""
    job = os.environ.get("CONTAINER_APP_JOB_NAME")
    execution = os.environ.get("CONTAINER_APP_JOB_EXECUTION_NAME")
    if not job or not execution:
        return None
    return {"provider": "azure_container_apps", "job": job, "execution": execution}


def execution_owner() -> dict[str, str] | None:
    azure_owner = azure_execution_owner()
    if azure_owner is not None:
        return azure_owner
    token = os.environ.get("LODGE_VM_WORKER_EXECUTION")
    try:
        fd = int(os.environ.get("LODGE_VM_WORKER_OWNER_FD", ""))
    except ValueError:
        return None
    if not token or not settings.worker_recovery_lock_dir:
        return None
    if not holds_owner_lock(settings.worker_recovery_lock_dir, token, fd):
        return None
    return {"provider": "docker_vm", "execution": token}


class ResourceMeteringMiddleware(dramatiq.Middleware):
    def __init__(self) -> None:
        self._current = threading.local()

    def before_process_message(self, broker: Any, message: Any) -> None:
        self._current.reservations = []
        raw = message.options.get("tenant_id")
        try:
            tenant_id = uuid.UUID(str(raw)) if raw is not None else None
            with get_control_session() as session:
                rows = admit_scoped_resources(
                    session,
                    tenant_id=tenant_id,
                    project_id=None,
                    quantities=WORKER_ATTEMPT_QUANTITIES,
                    operation_id=uuid.uuid4(),
                    kind=admission_kind(message.actor_name),
                    enforce=message.actor_name not in CLEANUP_ACTORS,
                )
                owner = execution_owner()
                for row in rows:
                    row.details = {
                        **row.details,
                        "actor": message.actor_name,
                        "message_id": message.message_id,
                        **(
                            {
                                "execution_owner": owner,
                                "recovery_checked_at": datetime.now(UTC).isoformat(),
                            }
                            if owner
                            else {}
                        ),
                    }
                reservations = [(row.id, row.metric, row.tenant_id) for row in rows]
                session.commit()
        except AdmissionRefused as exc:
            # Keep the original task queued and cancellable. Delay instead of
            # consuming its retry allowance or marking unexecuted work done.
            options = {
                **message.options,
                "resource_wait_reason": exc.reason,
                "resource_wait_metric": exc.metric,
            }
            self._defer(broker, message, options, exc)
        except Exception as exc:
            # Dramatiq logs ordinary before-hook exceptions and runs the actor;
            # SkipMessage is required to keep accounting failures fail-closed.
            self._defer(broker, message, message.options, exc)
        self._current.tenant_id = tenant_id
        self._current.reservations = reservations
        self._current.wall = time.monotonic_ns()
        self._current.cpu = time.thread_time_ns()

    @staticmethod
    def _defer(broker: Any, message: Any, options: dict, cause: Exception) -> None:
        try:
            broker.enqueue(message.copy(options=options), delay=60_000)
        except Exception:
            # A failed requeue must never fall through to paid execution. Keep
            # the original in the broker's dead-letter queue for operator replay.
            message.fail()
            logger.exception("Could not defer resource-blocked message %s", message.message_id)
        else:
            logger.warning("Deferred message %s: %s", message.message_id, cause)
            if message.actor_name == "process_connector_sync":
                try:
                    from backend.modules.billing.plan_limits import job_slot_wait_message
                    from backend.workers.connector_capacity_progress import (
                        WAIT_LABEL,
                        WAIT_MESSAGE,
                        WAIT_PHASE,
                        record_connector_capacity_wait,
                    )
                    from backend.workers.connectors.progress import (
                        update_pipeline_connector_progress,
                    )

                    raw_tenant = message.options.get("tenant_id")
                    tenant_id = uuid.UUID(str(raw_tenant)) if raw_tenant is not None else None
                    if (
                        isinstance(cause, AdmissionRefused)
                        and cause.reason == "allowance_exhausted"
                    ):
                        label = "Waiting for usage"
                        status_message = (
                            "This import needs available usage. "
                            "An organization administrator can review the limit."
                        )
                    elif isinstance(cause, AdmissionRefused) and cause.reason in HARD_PLAN_LIMITS:
                        label = FREE_WAIT_LABEL
                        status_message = free_wait_message(
                            cause.metric, trial=cause.reason == TRIAL_LIMIT_REACHED
                        )
                    elif isinstance(cause, AdmissionRefused) and cause.reason in BILLING_BLOCKS:
                        label = "Waiting for billing"
                        status_message = (
                            "This organization is read-only for billing. The import "
                            "resumes once an administrator resolves it in Billing & Usage."
                        )
                    elif (
                        isinstance(cause, AdmissionRefused)
                        and cause.reason == "concurrency_exhausted"
                    ):
                        label, status_message = WAIT_LABEL, WAIT_MESSAGE
                        with get_control_session() as plan_session:
                            plan_wait = job_slot_wait_message(plan_session, tenant_id)
                        if plan_wait is not None:
                            label, status_message = "Waiting for a job slot", plan_wait
                    else:
                        label = "Waiting to start"
                        status_message = "Lodge cannot start this import yet and will retry."
                    with get_control_session() as session:
                        waiting = record_connector_capacity_wait(
                            session, message, tenant_id, label=label, status_message=status_message
                        )
                    if waiting is not None:
                        job_id, connector_id, context = waiting
                        try:
                            from backend.core.connectors.jobs.dispatch import (
                                renew_owned_dispatch_lock,
                            )

                            renew_owned_dispatch_lock(connector_id, job_id)
                        except Exception:
                            logger.exception("Could not renew connector lock for %s", job_id)
                        update_pipeline_connector_progress(
                            job_id=job_id,
                            dispatch_context=context,
                            counts={"status_message": status_message},
                            phase=WAIT_PHASE,
                            phase_label=label,
                            session_factory=get_control_session,
                            message=status_message,
                            require_pending_capacity=True,
                        )
                except Exception:
                    # Progress reporting must never prevent a successful deferral.
                    logger.exception("Could not record capacity wait for %s", message.message_id)
        raise SkipMessage from cause

    def after_process_message(
        self,
        broker: Any,
        message: Any,
        *,
        result: Any = None,
        exception: Any = None,
    ) -> None:
        self._finish(exception is not None)

    def after_skip_message(self, broker: Any, message: Any) -> None:
        self._finish(True)

    def _finish(self, failed: bool) -> None:
        reservations = getattr(self._current, "reservations", [])
        if not reservations:
            return
        self._current.reservations = []
        quantities = {
            "compute_ms": worker_compute_ms(
                (time.monotonic_ns() - self._current.wall) // 1_000_000
            ),
            "cpu_ms": max(0, (time.thread_time_ns() - self._current.cpu) // 1_000_000),
        }
        try:
            with get_control_session() as session:
                for admission_id, metric, tenant_id in reservations:
                    settle(
                        session,
                        admission_id=admission_id,
                        tenant_id=tenant_id,
                        actual=quantities[metric],
                        failed=failed,
                    )
                session.commit()
        except Exception:
            logger.exception(
                "Worker resource settlement failed; reservations=%s quantities=%s failed=%s",
                reservations,
                quantities,
                failed,
            )
