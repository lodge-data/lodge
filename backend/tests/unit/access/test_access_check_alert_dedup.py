"""Persona-check alerts fire on a new problem, not on every change in its counts."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.modules.permissions.view_as import check_alerts
from backend.modules.permissions.view_as.check_alerts import alert_if_new, alert_key, summary

LENA = str(uuid.uuid4())
ADAIR = str(uuid.uuid4())


def _drift(persona_id: str, name: str, group: str, gained: int, lost: int) -> dict:
    return {
        "persona_id": persona_id,
        "persona": name,
        "group": group,
        "gained": [str(uuid.uuid4()) for _ in range(gained)],
        "lost": [str(uuid.uuid4()) for _ in range(lost)],
    }


class FakeSession:
    """Records each alert's title; the database side is stubbed out."""

    def __init__(self) -> None:
        self.titles: list[str] = []
        self.project = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())

    def get(self, model, key):
        return self.project

    def add(self, row) -> None:
        self.titles.append(row.payload["title"])

    def flush(self) -> None:
        return None


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch) -> FakeSession:
    monkeypatch.setattr(check_alerts, "build_domain_event", lambda **kw: SimpleNamespace(**kw))
    monkeypatch.setattr(check_alerts, "notification_event_fields", lambda event: {})
    monkeypatch.setattr(check_alerts, "persist_person_owned_notifications", lambda *a: None)
    monkeypatch.setattr(check_alerts, "_recipients", lambda *a: [])
    return FakeSession()


def _check(state, session: FakeSession, result: dict) -> None:
    previous = state.result
    state.result = result
    alert_if_new(session, state, previous)


def test_counts_moving_on_a_known_problem_stay_quiet(session: FakeSession) -> None:
    sent = session.titles
    state = SimpleNamespace(
        project_id=uuid.uuid4(), result={}, alerted_fingerprint=None, fingerprint="x"
    )
    _check(state, session, {"drift": [_drift(LENA, "Lena Morrow", "entity:Athlete", 15, 0)]})
    assert sent == ["Access changed for Lena Morrow"]

    # Records synced and released: Lena's counts move, the problem is the same.
    _check(state, session, {"drift": [_drift(LENA, "Lena Morrow", "entity:Athlete", 12, 0)]})
    _check(state, session, {"drift": [_drift(LENA, "Lena Morrow", "entity:Athlete", 18, 0)]})
    assert len(sent) == 1

    # A new problem alerts again.
    _check(
        state,
        session,
        {
            "drift": [
                _drift(LENA, "Lena Morrow", "entity:Athlete", 18, 0),
                _drift(ADAIR, "Adair Burke", "entity:Intake submission", 0, 3),
            ]
        },
    )
    assert sent[-1] == "Access changed for 2 people"

    # Fewer problems than were alerted on stay quiet.
    _check(state, session, {"drift": [_drift(LENA, "Lena Morrow", "entity:Athlete", 18, 0)]})
    assert len(sent) == 2

    # Passing clears it, so the same problem coming back alerts again.
    _check(state, session, {})
    assert state.alerted_fingerprint is None
    _check(state, session, {"drift": [_drift(LENA, "Lena Morrow", "entity:Athlete", 1, 0)]})
    assert len(sent) == 3


def test_alert_key_ignores_counts_but_not_direction() -> None:
    more = {"drift": [_drift(LENA, "Lena Morrow", "entity:Athlete", 3, 0)]}
    many_more = {"drift": [_drift(LENA, "Lena Morrow", "entity:Athlete", 30, 0)]}
    fewer = {"drift": [_drift(LENA, "Lena Morrow", "entity:Athlete", 0, 3)]}
    assert alert_key(more) == alert_key(many_more)
    assert alert_key(more) != alert_key(fewer)
    assert alert_key({}) is None


def test_summary_reads_as_plain_sentences() -> None:
    title, message = summary(
        {
            "violations": [
                {
                    "persona_id": ADAIR,
                    "persona": "Adair Burke",
                    "group": "entity:Contract",
                    "expect": "none",
                }
            ],
            "drift": [_drift(LENA, "Lena Morrow", "entity:Organization", 2, 17)],
        }
    )
    assert title == "Access changed for 2 people"
    assert message == (
        "Adair Burke can open Contract records they should not. "
        "Lena Morrow now sees 2 more and 17 fewer Organization records than last approved. "
        "Review it on the Checks page."
    )
