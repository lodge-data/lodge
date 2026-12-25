"""Which model judges entity-resolution pairs.

The contract's ``llm_judge_model`` when set, else GPT-6 Luna. The default may
fall back to the preferred Codex agent when this deployment cannot serve it,
and every judged pair records the model that actually judged. An explicit pin
never falls back: an unavailable pinned model holds the run.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.core.llm import dispatch
from backend.core.llm.dispatch import get_agent_for_model
from backend.models.pipelines.llm_models import LLMModel
from backend.modules.ontology.identity_resolution.candidates.llm_judge_dispatch import (
    RESOLUTION_JUDGE_DEFAULT_MODEL,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    run_llm_judge_pair_scores,
)
from backend.modules.ontology.identity_resolution.outcomes import SAME_ENTITY
from backend.modules.ontology.identity_resolution.types import AdjudicatorFailedError
from backend.tests.unit.agent.llm_judge_test_helpers import FakeClient, entity, pair_key

pytestmark = pytest.mark.unit


def _agent(model: str) -> SimpleNamespace:
    return SimpleNamespace(
        api_key="k",
        base_url="https://chatgpt.com/backend-api/codex",
        model=model,
        provider="chatgpt_codex",
    )


class _Deployment:
    """Fakes the models this deployment can serve."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, available: set[str], preferred: str):
        self.requested: list[str] = []
        self.client = FakeClient(lambda _prompt: (SAME_ENTITY, 0.99))

        def _exact(_session: object, model_id: str, **_kwargs: object) -> SimpleNamespace:
            self.requested.append(model_id)
            if model_id not in available:
                raise RuntimeError(f"Selected Codex model {model_id!r} is unavailable.")
            return _agent(model_id)

        monkeypatch.setattr("backend.core.llm.dispatch.get_agent_for_model", _exact)
        monkeypatch.setattr(
            "backend.core.llm.dispatch.get_preferred_codex_agent",
            lambda _s, **_kw: _agent(preferred),
        )
        monkeypatch.setattr(
            "backend.core.llm.client.make_sync_chat_client", lambda _agent, **_kw: self.client
        )
        monkeypatch.setattr(
            "backend.modules.asset_graph.assets.document_entity_resolver.validate_llm_base_url",
            lambda *_a, **_k: None,
        )


def _judge(**kwargs: object):
    a, b = entity("Acme"), entity("Acme Corp")
    result = run_llm_judge_pair_scores(
        object(), entities=[a, b], pair_keys={pair_key(a, b)}, **kwargs
    )
    assert result is not None
    (verdict,) = result.outcomes.values()
    return verdict


def test_the_default_judge_is_gpt_6_luna() -> None:
    assert RESOLUTION_JUDGE_DEFAULT_MODEL == "gpt-6-luna"


def test_default_picks_gpt_6_luna_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    deployment = _Deployment(
        monkeypatch, available={"gpt-6-luna", "gpt-5.6-sol"}, preferred="gpt-5.6-sol"
    )

    verdict = _judge()

    assert deployment.requested == ["gpt-6-luna"]
    assert verdict.model == "gpt-6-luna"


def test_an_explicit_pin_is_honoured(monkeypatch: pytest.MonkeyPatch) -> None:
    deployment = _Deployment(
        monkeypatch, available={"gpt-6-luna", "gpt-5.6-terra"}, preferred="gpt-5.6-sol"
    )

    verdict = _judge(required_model="gpt-5.6-terra")

    assert deployment.requested == ["gpt-5.6-terra"]
    assert verdict.model == "gpt-5.6-terra"


def test_default_falls_back_to_the_preferred_agent_and_records_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployment = _Deployment(monkeypatch, available={"gpt-5.6-sol"}, preferred="gpt-5.6-sol")

    verdict = _judge()

    assert deployment.requested == ["gpt-6-luna"]
    assert deployment.client.calls > 0
    assert verdict.model == "gpt-5.6-sol"


def test_an_unavailable_explicit_pin_holds_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    deployment = _Deployment(monkeypatch, available={"gpt-6-luna"}, preferred="gpt-6-luna")

    with pytest.raises(AdjudicatorFailedError, match="contract requires gpt-5.6-terra"):
        _judge(required_model="gpt-5.6-terra")
    assert deployment.client.calls == 0


def _model(session: Session, provider: str, model_id: str, **overrides: object) -> None:
    session.add(
        LLMModel(
            provider=provider,
            model_id=model_id,
            display_name=model_id,
            supports_tools=True,
            client_type="chatgpt_codex" if provider == "chatgpt_codex" else "openai_compat",
            **overrides,
        )
    )
    session.commit()


@pytest.fixture
def _every_provider_configured(monkeypatch: pytest.MonkeyPatch):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    monkeypatch.setattr(dispatch, "model_is_available", lambda row: row.enabled)
    monkeypatch.setattr(dispatch, "provider_credentials", lambda _p, _s: ("key", None))
    with principal_scope(AccessPrincipal("user", "operator", True)), tenant_scope(None):
        yield


@pytest.mark.usefixtures("_every_provider_configured")
def test_agent_for_model_prefers_the_api_billed_openai_provider(db_session: Session) -> None:
    _model(db_session, "chatgpt_codex", "gpt-6-luna")
    _model(db_session, "openai", "gpt-6-luna")
    _model(db_session, "openai", "gpt-5.6-sol")

    agent = get_agent_for_model(db_session, "gpt-6-luna")

    assert (agent.provider, agent.model) == ("openai", "gpt-6-luna")


@pytest.mark.usefixtures("_every_provider_configured")
def test_agent_for_model_uses_codex_when_it_is_the_only_provider(db_session: Session) -> None:
    _model(db_session, "chatgpt_codex", "gpt-6-luna")

    agent = get_agent_for_model(db_session, "gpt-6-luna")

    assert (agent.provider, agent.model) == ("chatgpt_codex", "gpt-6-luna")


@pytest.mark.usefixtures("_every_provider_configured")
@pytest.mark.parametrize(
    ("registered", "match"),
    [(None, "not registered"), ({"enabled": False}, "not available")],
)
def test_agent_for_model_never_substitutes_another_model(
    db_session: Session, registered: dict[str, object] | None, match: str
) -> None:
    _model(db_session, "openai", "gpt-5.6-sol")
    if registered is not None:
        _model(db_session, "openai", "gpt-6-luna", **registered)

    with pytest.raises(RuntimeError, match=match):
        get_agent_for_model(db_session, "gpt-6-luna")
