"""An audit event queues a delivery only when a destination can receive it.

With no destination configured, a ``deliver_event`` message would only load the
event, find no destination and return.
"""

from __future__ import annotations

import sys
import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import Session, delete

from backend.config import settings
from backend.core.ops.audit_log import record_event
from backend.models.audit.destinations import AuditDestination

pytestmark = pytest.mark.integration


@pytest.fixture
def sends(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    sent: list[str] = []
    fake_worker = SimpleNamespace(deliver_event=SimpleNamespace(send=sent.append))
    monkeypatch.setitem(sys.modules, "backend.workers.audit.streaming", fake_worker)
    monkeypatch.setattr(settings, "deployment_plan", "enterprise")
    return sent


@pytest.fixture(autouse=True)
def _no_destinations(db_session: Session) -> None:
    db_session.exec(delete(AuditDestination))  # type: ignore[call-overload]
    db_session.commit()


def _destination(db_session: Session, *, enabled: bool) -> None:
    db_session.add(
        AuditDestination(
            id=uuid.uuid4(),
            name=f"siem-{uuid.uuid4().hex[:6]}",
            url="https://siem.example.com/ingest",
            hmac_secret="x" * 32,
            enabled=enabled,
        )
    )
    db_session.commit()


def test_no_delivery_is_queued_without_an_enabled_destination(
    db_session: Session, sends: list[str]
) -> None:
    _destination(db_session, enabled=False)

    record_event(session=db_session, event_type="system.quiet_tick")

    assert sends == []


def test_a_delivery_is_queued_once_a_destination_is_enabled(
    db_session: Session, sends: list[str]
) -> None:
    _destination(db_session, enabled=False)
    _destination(db_session, enabled=True)

    record_event(session=db_session, event_type="admin.settings.update")

    assert len(sends) == 1
