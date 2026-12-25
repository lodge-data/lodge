"""LODGE_PROFILE_SUMMARY_LLM kill-switch for read-path summary generation."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.service import (
    ensure_entity_profile,
    entity_profile_source_fingerprint,
)
from backend.modules.ontology.entity_profiles.summary import (
    PROFILE_SUMMARY_LLM_ENV,
    profile_summary_llm_enabled,
)


@pytest.mark.parametrize("value", ["off", "0", "false", "disabled", " OFF "])
def test_switch_disables(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PROFILE_SUMMARY_LLM_ENV, value)
    assert profile_summary_llm_enabled() is False


@pytest.mark.parametrize("value", [None, "", "on", "true"])
def test_switch_defaults_enabled(value: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    if value is None:
        monkeypatch.delenv(PROFILE_SUMMARY_LLM_ENV, raising=False)
    else:
        monkeypatch.setenv(PROFILE_SUMMARY_LLM_ENV, value)
    assert profile_summary_llm_enabled() is True


def _entity(db_session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Jarvon Caldwell",
        aliases=[],
        properties={},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def test_fingerprint_and_generation_agree_under_switch(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Toggling the switch must not cause per-read rematerialization storms.

    The fingerprint embeds which summary generator applies; if generation
    consulted the switch but fingerprinting did not, every read after a
    toggle would mismatch and rematerialize (calling the provider again).
    """

    entity = _entity(db_session, project)

    monkeypatch.setenv(PROFILE_SUMMARY_LLM_ENV, "off")
    fingerprint_off = entity_profile_source_fingerprint(db_session, entity)
    profile = ensure_entity_profile(db_session, entity)
    assert profile.source_fingerprint == fingerprint_off
    # Stable across reads while the switch holds: no rematerialization.
    again = ensure_entity_profile(db_session, entity)
    assert again.source_fingerprint == fingerprint_off

    monkeypatch.setenv(PROFILE_SUMMARY_LLM_ENV, "on")
    fingerprint_on = entity_profile_source_fingerprint(db_session, entity)
    assert fingerprint_on != fingerprint_off


def test_disabled_switch_never_touches_provider(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    entity = _entity(db_session, project)
    monkeypatch.setenv(PROFILE_SUMMARY_LLM_ENV, "off")

    def _explode(*args: object, **kwargs: object) -> None:
        raise AssertionError("provider path must not be touched when disabled")

    monkeypatch.setattr("backend.core.llm.client.make_sync_chat_client", _explode)
    profile = ensure_entity_profile(db_session, entity)
    assert profile.summary  # deterministic summary still materializes
