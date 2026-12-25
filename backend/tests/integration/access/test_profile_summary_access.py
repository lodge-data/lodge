"""Profile summaries admit model inputs before resolving or calling a provider."""

import json
from types import SimpleNamespace

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.sources import empty_profile_sources
from backend.modules.ontology.entity_profiles.summary import (
    llm_generated_summary,
    profile_summary_prompt,
)
from backend.modules.ontology.entity_profiles.summary_admission import model_summary_admitted
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_operation
from backend.tests.unit.access.test_marking_write_protection import _entity


def test_agent_refused_value_never_reaches_the_summary_provider(
    db_session: Session, project: Project, member: User, monkeypatch
):
    entity = _entity(db_session, project, salary=187654)
    sources = empty_profile_sources()
    keys = define_dimension(db_session, project, "summary-model", ["staff"])
    restrict_operation(
        db_session, keys, "entity", entity.id, "agent", "staff", property_name="salary"
    )
    calls = []

    def provider(*args):
        calls.append(args)
        raise RuntimeError("Provider is disabled in this regression")

    monkeypatch.setenv("LODGE_PROFILE_SUMMARY_LLM", "on")
    monkeypatch.setattr("backend.core.llm.dispatch.get_active_agent", provider)
    with _as(project, member) as principal:
        assert llm_generated_summary(db_session, entity, {"salary": 187654}, sources) is None
        assert calls == []
        grant_principal(db_session, keys, principal, "staff")
        assert model_summary_admitted(db_session, entity, sources)
        assert llm_generated_summary(db_session, entity, {"salary": 187654}, sources) is None
        assert len(calls) == 1


def test_profile_prompt_keeps_complete_source_context():
    value = "Complete evidence " * 20000 + "END OF FULL EVIDENCE"
    entity = SimpleNamespace(
        id="one",
        entity_type="record",
        canonical_name="Record",
        aliases=[],
        mention_count=1,
        source_documents=[],
        context_summary="",
    )
    prompt = profile_summary_prompt(entity, {"evidence": value}, empty_profile_sources())
    payload = json.loads(prompt.split("Evidence JSON:\n", 1)[1])
    assert payload["entity"]["properties"]["evidence"] == value
