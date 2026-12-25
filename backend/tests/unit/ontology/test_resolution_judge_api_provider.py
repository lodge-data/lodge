"""The resolution judge runs on an API-billed provider from a background worker.

A resolution worker carries no signed-in principal, and the ChatGPT Codex login
is reachable only by a signed-in system administrator. The judge therefore
resolves its model on the ``openai`` provider first, sends every request as the
run's tenant so spend is admitted and settled for that tenant, and uses the
Codex login only where it is genuinely available. With neither, the preflight
reports no adjudicator and the run goes to human review.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.core.llm import dispatch, providers
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.pipelines.llm_models import LLMModel
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.llm_judge_dispatch import (
    llm_judge_available,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_HUMAN_REVIEW,
    RESOLUTION_ENGINE_LLM_JUDGE,
    run_llm_judge_pair_scores,
)
from backend.modules.ontology.identity_resolution.outcomes import SAME_ENTITY
from backend.modules.ontology.identity_resolution.runs.contract_preflight import (
    validated_resolution_contract,
)
from backend.modules.ontology.identity_resolution.types import AdjudicatorFailedError
from backend.tests.unit.agent.llm_judge_test_helpers import FakeClient, entity, pair_key

pytestmark = pytest.mark.unit


def _register(session: Session, provider: str, model_id: str = "gpt-6-luna") -> None:
    existing = session.exec(
        select(LLMModel).where(LLMModel.provider == provider, LLMModel.model_id == model_id)
    ).first()
    if existing is not None:
        existing.enabled = True
        session.add(existing)
    else:
        session.add(
            LLMModel(
                provider=provider,
                model_id=model_id,
                display_name=model_id,
                supports_tools=True,
                supports_reasoning=True,
                client_type="chatgpt_codex"
                if provider == "chatgpt_codex"
                else "responses_websocket",
                enabled=True,
            )
        )
    session.commit()


class _Deployment:
    """Real provider gating, with the OpenAI key, Codex login and transports faked."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, *, openai_key: bool, codex_login: bool
    ) -> None:
        self.requests: list[dict[str, Any]] = []
        self.admitted: list[tuple[uuid.UUID | None, str, str]] = []
        self.settled: list[dict[str, Any] | None] = []
        answer = FakeClient(lambda _prompt: (SAME_ENTITY, 0.97))
        original_credentials = providers.provider_credentials

        def _credentials(name: str, session: Any = None):
            if name == "openai":
                return ("sk-test", None) if openai_key else (None, None)
            return original_credentials(name, session)

        monkeypatch.setattr(providers, "provider_credentials", _credentials)
        monkeypatch.setattr(dispatch, "provider_credentials", _credentials)
        monkeypatch.setattr(
            "backend.core.llm.chatgpt_codex.chatgpt_codex_auth_available", lambda: codex_login
        )

        deployment = self

        class _Transport:
            def __init__(self, provider: str) -> None:
                self.chat = SimpleNamespace(completions=self)
                self._provider = provider

            def create(self, **kwargs: Any) -> Any:
                deployment.requests.append({"provider": self._provider, **kwargs})
                response = answer.chat.completions.create(**kwargs)
                response.usage = {"prompt_tokens": 100, "completion_tokens": 20}
                return response

        monkeypatch.setattr("openai.OpenAI", lambda **_kw: _Transport("openai"))
        monkeypatch.setattr(
            "backend.core.llm.chatgpt_codex.make_chatgpt_codex_sync_client",
            lambda **_kw: _Transport("chatgpt_codex"),
        )
        monkeypatch.setattr(
            "backend.modules.asset_graph.assets.document_entity_resolver.validate_llm_base_url",
            lambda *_a, **_k: None,
        )

        def _admit(agent: Any, **_kwargs: Any) -> Any:
            deployment.admitted.append((get_tenant_id(), agent.provider, agent.model))
            return SimpleNamespace(agent=agent)

        def _finish(_call: Any, usage: Any, *, failed: bool = False) -> None:
            assert not failed
            deployment.settled.append(usage)

        monkeypatch.setattr("backend.core.llm.funded_client.admit", _admit)
        monkeypatch.setattr("backend.core.llm.funded_client.finish", _finish)


def _judge(session: Session, project: Project, **kwargs: Any):
    a, b = entity("Acme"), entity("Acme Corp")
    return run_llm_judge_pair_scores(
        session,
        entities=[a, b],
        pair_keys={pair_key(a, b)},
        tenant_id=project.tenant_id,
        **kwargs,
    )


def test_a_worker_without_an_admin_judges_on_openai_gpt_6_luna(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register(db_session, "openai")
    _register(db_session, "chatgpt_codex")
    # The Codex login exists, but a worker has no signed-in administrator.
    deployment = _Deployment(monkeypatch, openai_key=True, codex_login=True)

    with principal_scope(None):
        result = _judge(db_session, project)

    assert result is not None
    (verdict,) = result.outcomes.values()
    assert verdict.outcome == SAME_ENTITY
    assert verdict.model == "gpt-6-luna"
    assert deployment.requests
    assert {request["provider"] for request in deployment.requests} == {"openai"}
    for request in deployment.requests:
        assert request["model"] == "gpt-6-luna"
        assert request["response_format"]["json_schema"]["strict"] is True
        assert request["reasoning_effort"] == "medium"
        # A reasoning model rejects sampling settings, and no output cap is sent.
        assert "temperature" not in request
        assert "max_tokens" not in request
        assert "max_completion_tokens" not in request


def test_every_judge_request_is_admitted_and_settled_for_the_runs_tenant(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register(db_session, "openai")
    deployment = _Deployment(monkeypatch, openai_key=True, codex_login=False)

    with principal_scope(None):
        _judge(db_session, project)

    assert len(deployment.admitted) == len(deployment.requests) >= 2
    assert set(deployment.admitted) == {(project.tenant_id, "openai", "gpt-6-luna")}
    assert deployment.settled == [{"prompt_tokens": 100, "completion_tokens": 20}] * len(
        deployment.requests
    )


def test_a_system_admin_run_may_use_the_codex_login(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register(db_session, "chatgpt_codex")
    deployment = _Deployment(monkeypatch, openai_key=False, codex_login=True)

    with principal_scope(AccessPrincipal("user", "operator", True)):
        result = _judge(db_session, project)

    assert result is not None
    assert {request["provider"] for request in deployment.requests} == {"chatgpt_codex"}
    assert {admitted[1] for admitted in deployment.admitted} == {"chatgpt_codex"}


def test_an_unavailable_explicit_pin_holds_the_run(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _register(db_session, "openai")
    deployment = _Deployment(monkeypatch, openai_key=True, codex_login=False)

    with principal_scope(None), pytest.raises(AdjudicatorFailedError, match="contract requires"):
        _judge(db_session, project, required_model="gpt-unserved-model")
    assert deployment.requests == []


def _contract(session: Session, project: Project) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        cannot_link_rules=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={"allow_sql_only_blocking": True},
        qa_sample_size=5,
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
        metadata_json={},
    )
    session.add(contract)
    session.commit()
    return contract


@pytest.mark.parametrize(
    ("openai_key", "expected_engine"),
    [(True, RESOLUTION_ENGINE_LLM_JUDGE), (False, RESOLUTION_ENGINE_HUMAN_REVIEW)],
)
def test_the_preflight_selects_the_judge_only_when_the_api_path_is_usable(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    openai_key: bool,
    expected_engine: str,
) -> None:
    _register(db_session, "openai")
    _register(db_session, "chatgpt_codex")
    _Deployment(monkeypatch, openai_key=openai_key, codex_login=True)
    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.candidates.scorer_config."
        "learned_scorer_remote_url",
        lambda: None,
    )
    contract = _contract(db_session, project)

    with principal_scope(None):
        _, selected = validated_resolution_contract(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            legacy_scorer_url=lambda: None,
        )
        assert llm_judge_available(db_session) is openai_key

    assert selected == expected_engine
