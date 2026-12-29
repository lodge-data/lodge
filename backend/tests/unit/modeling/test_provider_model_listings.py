"""Each provider's official model list, parsed from recorded payloads.

No network: the parsers run on fixture JSON, and the fetch layer runs with an
injected fetcher (or a stubbed egress ``fetch``) so the URLs, headers and
failure handling are checked without a provider.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from lodge_egress import FetchResult

import backend.core.llm.provider_listing_fetch as listing_fetch
from backend.core.llm.chatgpt_codex import (
    ChatGPTCodexAuth,
    ChatGPTCodexAuthError,
    load_chatgpt_codex_auth,
)
from backend.core.llm.provider_listing_parse import (
    mode_from_model_id,
    parse_anthropic_models_page,
    parse_azure_deployments,
    parse_chatgpt_codex,
    parse_google_models_page,
    parse_openai_compatible,
    parse_openrouter,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "model_listings"


def _fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


def _by_id(models: list) -> dict:
    return {model.model_id: model for model in models}


class TestOpenAICompatibleList:
    def test_every_listed_id_is_kept_and_classified(self) -> None:
        models = _by_id(parse_openai_compatible(_fixture("openai_models.json")))

        assert set(models) == {
            "gpt-6.2-sol",
            "gpt-4o",
            "text-embedding-3-large",
            "gpt-4o-realtime-preview",
            "gpt-image-1",
            "whisper-1",
            "tts-1",
            "omni-moderation-latest",
        }
        assert models["gpt-6.2-sol"].mode == "chat"
        assert models["text-embedding-3-large"].mode == "embedding"
        for non_chat in ("gpt-4o-realtime-preview", "gpt-image-1", "whisper-1", "tts-1"):
            assert models[non_chat].mode == ""
        assert models["omni-moderation-latest"].mode == ""

    def test_the_list_states_no_capabilities_or_prices(self) -> None:
        model = _by_id(parse_openai_compatible(_fixture("openai_models.json")))["gpt-4o"]

        assert model.display_name is None
        assert model.input_price_per_1m is None
        assert model.supports_tools is None
        assert model.context_window is None

    def test_minimax_uses_the_same_format(self) -> None:
        models = _by_id(parse_openai_compatible(_fixture("minimax_models.json")))

        assert set(models) == {"MiniMax-M3", "MiniMax-M2.7"}
        assert all(model.mode == "chat" for model in models.values())

    def test_a_payload_without_data_is_an_error(self) -> None:
        with pytest.raises(ValueError):
            parse_openai_compatible({"error": {"message": "invalid key"}})


class TestGoogleList:
    def test_pages_carry_models_and_the_next_token(self) -> None:
        first, token = parse_google_models_page(_fixture("google_models_page1.json"))
        second, last_token = parse_google_models_page(_fixture("google_models_page2.json"))

        assert token == "Ch5tb2RlbHMvZ2VtaW5pLWVtYmVkZGluZy0wMDE="
        assert last_token is None
        flash = _by_id(first)["gemini-3.5-flash"]
        assert flash.mode == "chat"
        assert flash.display_name == "Gemini 3.5 Flash"
        assert flash.context_window == 1048576
        assert flash.supports_reasoning is True
        assert _by_id(first)["gemini-embedding-001"].mode == "embedding"
        second_by_id = _by_id(second)
        assert second_by_id["gemini-3.1-flash-tts-preview"].mode == ""
        assert second_by_id["imagen-4.0-generate-001"].mode == ""

    def test_a_model_without_thinking_states_no_reasoning(self) -> None:
        first, _ = parse_google_models_page(_fixture("google_models_page1.json"))

        assert _by_id(first)["gemini-embedding-001"].supports_reasoning is None


class TestOpenRouterList:
    def test_prices_convert_from_per_token_to_per_million(self) -> None:
        astra = _by_id(parse_openrouter(_fixture("openrouter_models.json")))["openai/gpt-6.3-astra"]

        assert astra.input_price_per_1m == pytest.approx(8.0)
        assert astra.output_price_per_1m == pytest.approx(40.0)
        assert astra.cached_input_price_per_1m == pytest.approx(0.4)
        assert astra.context_window == 1050000
        assert astra.display_name == "OpenAI: GPT-6.3 Astra"

    def test_capabilities_come_from_parameters_and_modalities(self) -> None:
        astra = _by_id(parse_openrouter(_fixture("openrouter_models.json")))["openai/gpt-6.3-astra"]

        assert astra.mode == "chat"
        assert astra.supports_tools is True
        assert astra.supports_reasoning is True
        assert astra.supports_vision is True

    def test_a_variable_price_router_stays_unpriced(self) -> None:
        auto = _by_id(parse_openrouter(_fixture("openrouter_models.json")))["openrouter/auto"]

        assert auto.input_price_per_1m is None
        assert auto.output_price_per_1m is None

    def test_an_image_output_model_is_not_chat(self) -> None:
        image = _by_id(parse_openrouter(_fixture("openrouter_models.json")))[
            "google/gemini-nano-banana-3"
        ]

        assert image.mode == ""


class TestChatGPTCodexList:
    def test_listed_models_are_offered_and_free_on_the_subscription(self) -> None:
        models = _by_id(parse_chatgpt_codex(_fixture("chatgpt_codex_models.json")))

        sol = models["gpt-6.2-sol"]
        assert sol.offered is True
        assert sol.display_name == "GPT-6.2-Sol (ChatGPT)"
        assert sol.context_window == 500000
        assert (sol.input_price_per_1m, sol.output_price_per_1m) == (0.0, 0.0)
        assert sol.supports_tools is True
        assert sol.supports_vision is True
        assert sol.supports_reasoning is True

    def test_hidden_models_are_served_but_not_offered(self) -> None:
        models = _by_id(parse_chatgpt_codex(_fixture("chatgpt_codex_models.json")))

        assert models["gpt-5.6-terra"].offered is False
        assert models["codex-auto-review"].offered is False

    def test_models_the_api_cannot_call_are_left_out(self) -> None:
        payload = _fixture("chatgpt_codex_models.json")
        payload["models"].append({"slug": "gpt-app-only", "supported_in_api": False})

        assert "gpt-app-only" not in _by_id(parse_chatgpt_codex(payload))


class TestAzureDeployments:
    def test_deployment_names_are_the_model_ids(self) -> None:
        models = _by_id(parse_azure_deployments(_fixture("azure_openai_deployments.json")))

        assert set(models) == {"gpt-6.1-terra", "embeddings-large"}
        assert models["gpt-6.1-terra"].mode == "chat"
        assert models["gpt-6.1-terra"].base_model == "gpt-6.1-terra"
        assert models["embeddings-large"].mode == "embedding"
        assert models["embeddings-large"].base_model == "text-embedding-3-large"


class TestAnthropicList:
    def test_parses_page_and_cursor(self) -> None:
        models, cursor = parse_anthropic_models_page(
            {
                "data": [
                    {"id": "claude-opus-5-6", "display_name": "Claude Opus 5.6"},
                    {"id": "claude-sonnet-5-6", "display_name": "Claude Sonnet 5.6"},
                ],
                "has_more": True,
                "last_id": "claude-sonnet-5-6",
            }
        )

        assert [m.model_id for m in models] == ["claude-opus-5-6", "claude-sonnet-5-6"]
        assert models[0].display_name == "Claude Opus 5.6"
        assert models[0].mode == "chat"
        assert cursor == "claude-sonnet-5-6"


def test_bare_id_classification() -> None:
    assert mode_from_model_id("gpt-6.2-sol") == "chat"
    assert mode_from_model_id("text-embedding-3-small") == "embedding"
    assert mode_from_model_id("dall-e-3") == ""


class _Recorder:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, dict[str, str], str]] = []

    def __call__(self, url: str, headers: dict[str, str], provider: str) -> Any:
        self.calls.append((url, headers, provider))
        return self.responses.pop(0)


def _credentials(monkeypatch: pytest.MonkeyPatch, key: str | None, base: str | None) -> None:
    monkeypatch.setattr(listing_fetch, "platform_credentials", lambda _provider: (key, base))


class TestListProviderModels:
    def test_openai_lists_with_a_bearer_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _credentials(monkeypatch, "sk-test", "https://api.openai.com/v1")
        recorder = _Recorder([_fixture("openai_models.json")])

        models = listing_fetch.list_provider_models("openai", get_json=recorder)

        assert len(models) == 8
        url, headers, provider = recorder.calls[0]
        assert url == "https://api.openai.com/v1/models"
        assert headers == {"authorization": "Bearer sk-test"}
        assert provider == "openai"

    def test_openrouter_uses_the_openrouter_parser(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _credentials(monkeypatch, "or-test", "https://openrouter.ai/api/v1")
        recorder = _Recorder([_fixture("openrouter_models.json")])

        models = _by_id(listing_fetch.list_provider_models("openrouter", get_json=recorder))

        assert recorder.calls[0][0] == "https://openrouter.ai/api/v1/models"
        assert recorder.calls[0][1] == {"authorization": "Bearer or-test"}
        assert models["openai/gpt-6.3-astra"].input_price_per_1m == pytest.approx(8.0)

    def test_openrouter_is_listable_publicly_without_a_platform_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _credentials(monkeypatch, None, "https://openrouter.ai/api/v1")
        recorder = _Recorder([_fixture("openrouter_models.json")])

        assert listing_fetch.provider_listable("openrouter") is True
        models = _by_id(listing_fetch.list_provider_models("openrouter", get_json=recorder))

        assert recorder.calls[0][0] == "https://openrouter.ai/api/v1/models"
        assert recorder.calls[0][1] == {}
        assert "openai/gpt-6.3-astra" in models

    def test_anthropic_pages_with_x_api_key_and_version_headers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _credentials(monkeypatch, "sk-ant-test", "https://api.anthropic.com/v1")
        recorder = _Recorder(
            [
                {
                    "data": [{"id": "claude-opus-5-6", "display_name": "Claude Opus 5.6"}],
                    "has_more": True,
                    "last_id": "claude-opus-5-6",
                },
                {
                    "data": [{"id": "claude-sonnet-5-6", "display_name": "Claude Sonnet 5.6"}],
                    "has_more": False,
                    "last_id": "claude-sonnet-5-6",
                },
            ]
        )

        models = listing_fetch.list_provider_models("anthropic", get_json=recorder)

        assert [m.model_id for m in models] == ["claude-opus-5-6", "claude-sonnet-5-6"]
        url1, headers1, prov1 = recorder.calls[0]
        url2, _, _ = recorder.calls[1]
        assert url1 == "https://api.anthropic.com/v1/models?limit=1000"
        assert headers1 == {"x-api-key": "sk-ant-test", "anthropic-version": "2023-06-01"}
        assert prov1 == "anthropic"
        assert "after_id=claude-opus-5-6" in url2

    def test_azure_surfaces_deployments_404_instead_of_listing_undeployed_models(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _credentials(monkeypatch, "az-test", "https://example-ai.services.ai.azure.com/openai/v1")

        def fake_get(url: str, headers: dict[str, str], provider: str) -> Any:
            raise listing_fetch.ProviderListingError("HTTP 404", status_code=404)

        with pytest.raises(listing_fetch.ProviderListingError, match="HTTP 404"):
            listing_fetch.list_provider_models("azure_openai", get_json=fake_get)

    def test_google_follows_every_page_with_the_key_in_a_header(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _credentials(
            monkeypatch, "g-test", "https://generativelanguage.googleapis.com/v1beta/openai"
        )
        recorder = _Recorder(
            [_fixture("google_models_page1.json"), _fixture("google_models_page2.json")]
        )

        models = listing_fetch.list_provider_models("google_ai_studio", get_json=recorder)

        assert len(models) == 4
        first_url, first_headers, _ = recorder.calls[0]
        second_url, _, _ = recorder.calls[1]
        assert first_url.startswith("https://generativelanguage.googleapis.com/v1beta/models?")
        assert "key=" not in first_url
        assert first_headers == {"x-goog-api-key": "g-test"}
        assert "pageToken=Ch5tb2RlbHMvZ2VtaW5pLWVtYmVkZGluZy0wMDE%3D" in second_url

    def test_google_stops_a_list_that_never_ends(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _credentials(monkeypatch, "g-test", "https://generativelanguage.googleapis.com/v1beta")
        endless = {"models": [], "nextPageToken": "again"}

        with pytest.raises(listing_fetch.ProviderListingError):
            listing_fetch.list_provider_models(
                "google_ai_studio", get_json=lambda *_args: dict(endless)
            )

    def test_azure_lists_deployments_on_the_resource(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _credentials(monkeypatch, "az-test", "https://example-ai.openai.azure.com/openai/v1")
        recorder = _Recorder([_fixture("azure_openai_deployments.json")])

        models = listing_fetch.list_provider_models("azure_openai", get_json=recorder)

        url, headers, _ = recorder.calls[0]
        assert (
            url == "https://example-ai.openai.azure.com/openai/deployments?api-version=2022-12-01"
        )
        assert headers == {"api-key": "az-test"}
        assert {m.model_id for m in models} == {"gpt-6.1-terra", "embeddings-large"}

    def test_codex_lists_with_the_login_headers_outside_an_admin_session(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "backend.core.llm.chatgpt_codex._read_chatgpt_codex_auth",
            lambda: ChatGPTCodexAuth(
                access_token="token", refresh_token="refresh", account_id="acct"
            ),
        )
        recorder = _Recorder([_fixture("chatgpt_codex_models.json")])

        assert listing_fetch.provider_listable("chatgpt_codex") is True
        listing_fetch.list_provider_models("chatgpt_codex", get_json=recorder)

        url, headers, _ = recorder.calls[0]
        assert url == "https://chatgpt.com/backend-api/codex/models?client_version=1.0.0"
        assert headers == {
            "authorization": "Bearer token",
            "originator": "codex_cli_rs",
            "chatgpt-account-id": "acct",
        }

    def test_codex_without_a_login_is_not_listable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def missing() -> ChatGPTCodexAuth:
            raise ChatGPTCodexAuthError("Codex auth file not found")

        monkeypatch.setattr("backend.core.llm.chatgpt_codex._read_chatgpt_codex_auth", missing)

        assert listing_fetch.provider_listable("chatgpt_codex") is False

    def test_codex_inference_auth_still_requires_a_system_admin(self) -> None:
        with pytest.raises(PermissionError):
            load_chatgpt_codex_auth()

    def test_a_provider_without_platform_credentials_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _credentials(monkeypatch, None, "https://api.openai.com/v1")

        with pytest.raises(listing_fetch.ProviderListingError):
            listing_fetch.list_provider_models("openai", get_json=_Recorder([]))

    def test_azure_without_an_endpoint_is_not_listable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _credentials(monkeypatch, "az-test", None)

        assert listing_fetch.provider_listable("azure_openai") is False


class TestEgressGetJson:
    def _stub_fetch(
        self, monkeypatch: pytest.MonkeyPatch, result: FetchResult, seen: dict[str, Any]
    ) -> None:
        def fake_fetch(url: str, **kwargs: Any) -> FetchResult:
            seen["url"] = url
            seen.update(kwargs)
            return result

        monkeypatch.setattr(listing_fetch, "fetch", fake_fetch)

    def test_reads_json_through_the_provider_allowlist(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, Any] = {}
        body = json.dumps({"data": []}).encode()
        self._stub_fetch(
            monkeypatch, FetchResult(200, "https://api.openai.com/v1/models", {}, body), seen
        )

        payload = listing_fetch.egress_get_json(
            "https://api.openai.com/v1/models", {"authorization": "Bearer k"}, "openai"
        )

        assert payload == {"data": []}
        authorize = seen["authorizer"]
        assert authorize("https://api.openai.com/v1/models") is True
        assert authorize("https://169.254.169.254/latest/meta-data") is False
        assert authorize("http://api.openai.com/v1/models") is False
        assert seen["timeout_seconds"] > 0
        assert seen["deadline_seconds"] > 0
        assert seen["headers"]["accept"] == "application/json"

    def test_a_non_200_status_is_a_listing_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._stub_fetch(
            monkeypatch, FetchResult(401, "https://api.openai.com/v1/models", {}, b"{}"), {}
        )

        with pytest.raises(listing_fetch.ProviderListingError, match="HTTP 401"):
            listing_fetch.egress_get_json("https://api.openai.com/v1/models", {}, "openai")

    def test_a_truncated_body_is_a_listing_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        result = FetchResult(200, "https://api.openai.com/v1/models", {}, b"{", truncated=True)
        self._stub_fetch(monkeypatch, result, {})

        with pytest.raises(listing_fetch.ProviderListingError, match="exceeded"):
            listing_fetch.egress_get_json("https://api.openai.com/v1/models", {}, "openai")

    def test_a_body_that_is_not_json_is_a_listing_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._stub_fetch(
            monkeypatch, FetchResult(200, "https://api.openai.com/v1/models", {}, b"<html>"), {}
        )

        with pytest.raises(listing_fetch.ProviderListingError, match="JSON"):
            listing_fetch.egress_get_json("https://api.openai.com/v1/models", {}, "openai")
