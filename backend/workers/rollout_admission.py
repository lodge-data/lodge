"""Dramatiq middleware that fences new work during a fleet rollout."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass

import dramatiq
from dramatiq.middleware import Shutdown, SkipMessage, TimeLimitExceeded

from backend.core.ops.queue_admission import (
    ADMISSION_REFRESH_SECONDS,
    MessageAdmissionDecision,
    message_admission_decision,
    release_message_admission,
    renew_message_admission,
    restore_message_admission,
)

logger = logging.getLogger(__name__)


@dataclass
class _ActiveAdmission:
    admission_id: str
    token: str
    stop: threading.Event


class RolloutAdmissionMiddleware(dramatiq.Middleware):
    """Make message start atomic with the deployer's rollout pause.

    While paused, a fetched message stays in the broker's acknowledgement set
    and waits without being redelivered. A graceful worker interrupt moves the
    original Redis message id back to its queue before skipping it, so the
    worker's normal acknowledgement is a no-op and no retry budget is consumed.
    """

    def __init__(self, *, fence: str, retry_seconds: float = 1.0) -> None:
        self.fence = fence
        self.retry_seconds = retry_seconds
        self._active: dict[str, _ActiveAdmission] = {}
        self._skipped_messages: set[int] = set()
        self._lock = threading.Lock()
        self._shutdown = threading.Event()

    def before_worker_shutdown(self, broker, worker):  # type: ignore[no-untyped-def]
        """Wake admission waiters without interrupting actors already running."""

        with self._lock:
            self._shutdown.set()

    def before_process_message(self, broker, message):  # type: ignore[no-untyped-def]
        admission_id = self._admission_id(message)
        token = uuid.uuid4().hex
        paused_logged = False
        if self._shutdown.is_set():
            self._durably_requeue_and_skip(broker, message, admission_id)
        try:
            while True:
                try:
                    decision = message_admission_decision(
                        broker.client,
                        fence=self.fence,
                        admission_id=admission_id,
                        token=token,
                    )
                except Exception:  # noqa: BLE001 - Redis recovery is the safety boundary
                    logger.warning(
                        "Worker admission unavailable for %s; holding message %s",
                        self.fence,
                        message.message_id,
                        exc_info=True,
                    )
                    if self._shutdown.wait(self.retry_seconds):
                        self._durably_requeue_and_skip(broker, message, admission_id)
                    continue
                if decision is MessageAdmissionDecision.ADMITTED:
                    break
                if decision is MessageAdmissionDecision.DUPLICATE:
                    # Another delivery with this Redis id owns the admission.
                    # Preserve the original payload while its owner runs. The
                    # short delay avoids a duplicate-delivery broker hot loop.
                    self._shutdown.wait(self.retry_seconds)
                    self._durably_requeue_and_skip(broker, message, admission_id)
                if not paused_logged:
                    logger.info(
                        "Worker rollout %s paused; holding message %s",
                        self.fence,
                        message.message_id,
                    )
                    paused_logged = True
                if self._shutdown.wait(self.retry_seconds):
                    self._durably_requeue_and_skip(broker, message, admission_id)
        except (Shutdown, TimeLimitExceeded) as interrupt:
            logger.info(
                "Worker interrupted while rollout %s held message %s; requeueing without retry",
                self.fence,
                message.message_id,
            )
            self._durably_requeue_and_skip(broker, message, admission_id, cause=interrupt)

        active = _ActiveAdmission(admission_id, token, threading.Event())
        with self._lock:
            shutting_down = self._shutdown.is_set()
            if not shutting_down:
                self._active[admission_id] = active
        if shutting_down:
            try:
                release_message_admission(
                    broker.client,
                    fence=self.fence,
                    admission_id=admission_id,
                    token=token,
                )
            except Exception:  # noqa: BLE001 - the owner lease expires safely
                logger.warning(
                    "Could not release admission %s during worker shutdown",
                    admission_id,
                    exc_info=True,
                )
            self._durably_requeue_and_skip(broker, message, admission_id)
        threading.Thread(
            target=self._refresh,
            args=(broker.client, active),
            name="worker-admission",
            daemon=True,
        ).start()

    def after_process_message(
        self,
        broker,
        message,
        *,
        result=None,
        exception=None,  # type: ignore[no-untyped-def]
    ) -> None:
        self._release(broker.client, self._admission_id(message))

    def after_skip_message(self, broker, message):  # type: ignore[no-untyped-def]
        admission_id = self._admission_id(message)
        with self._lock:
            if id(message) in self._skipped_messages:
                self._skipped_messages.remove(id(message))
                return
        self._release(broker.client, admission_id)

    @staticmethod
    def _admission_id(message) -> str:  # type: ignore[no-untyped-def]
        return str(message.options.get("redis_message_id") or message.message_id)

    def _refresh(self, client, active: _ActiveAdmission) -> None:  # type: ignore[no-untyped-def]
        while not active.stop.wait(ADMISSION_REFRESH_SECONDS):
            try:
                if renew_message_admission(
                    client,
                    fence=self.fence,
                    admission_id=active.admission_id,
                    token=active.token,
                ):
                    continue
                if restore_message_admission(
                    client,
                    fence=self.fence,
                    admission_id=active.admission_id,
                    token=active.token,
                ):
                    logger.warning("Restored worker admission lease %s", active.admission_id)
                    continue
                logger.error(
                    "Worker admission lease %s is owned by another token",
                    active.admission_id,
                )
            except Exception:  # noqa: BLE001 - retry until Redis returns
                logger.warning(
                    "Could not refresh worker admission %s; retrying",
                    active.admission_id,
                    exc_info=True,
                )
            if active.stop.wait(self.retry_seconds):
                return

    def _durably_requeue_and_skip(
        self,
        broker,
        message,
        admission_id: str,
        *,
        cause: BaseException | None = None,
    ) -> None:  # type: ignore[no-untyped-def]
        while True:
            try:
                broker.do_requeue(message.queue_name, admission_id)
                break
            except Exception:  # noqa: BLE001 - never ack before durable requeue
                logger.warning(
                    "Could not durably requeue rollout-held message %s; retrying",
                    message.message_id,
                    exc_info=True,
                )
                time.sleep(self.retry_seconds)
        with self._lock:
            self._skipped_messages.add(id(message))
        if cause is None:
            raise SkipMessage()
        raise SkipMessage() from cause

    def _release(self, client, message_id: str) -> None:  # type: ignore[no-untyped-def]
        with self._lock:
            active = self._active.pop(message_id, None)
        if active is None:
            return
        active.stop.set()
        try:
            release_message_admission(
                client,
                fence=self.fence,
                admission_id=active.admission_id,
                token=active.token,
            )
        except Exception:  # noqa: BLE001 - TTL reclaims a completed lease
            logger.warning(
                "Could not release worker admission %s; TTL will reclaim it",
                active.admission_id,
                exc_info=True,
            )


__all__ = ["RolloutAdmissionMiddleware"]
