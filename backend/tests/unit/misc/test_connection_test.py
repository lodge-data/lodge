"""The post-save connection test: classification, plain wording, secret masking."""

from backend.core.connectors.connection_test import (
    SecretNoun,
    in_sentence,
    plain_error_message,
    run_connection_test,
    secret_noun,
)
from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.errors import ConnectorError, ConnectorErrorKind
from backend.core.connectors.sources.http_dataset.auth import AUTH_TYPES


class _ReasonSource:
    def __init__(self, ok: bool, reason: str | None = None):
        self._result = (ok, reason)

    def check_connection(self):
        return self._result


class _ClassifiedSource:
    def __init__(self, error: ConnectorError | None):
        self._error = error

    def connection_error(self):
        return self._error


class _CrashingSource:
    def check_connection(self):
        raise RuntimeError("boom with sk-live-abcdef")

    @staticmethod
    def categorize_error(exc):
        return ConnectorError.from_kind(ConnectorErrorKind.NETWORK, message=str(exc))


def test_classified_rejection_reads_as_plain_words():
    outcome = run_connection_test(
        _ClassifiedSource(
            ConnectorError.from_kind(ConnectorErrorKind.AUTH_REVOKED, message="401 Unauthorized")
        ),
        credentials={"api_key": "sk-live-abcdef"},
        noun=SecretNoun("The API key", False),
    )
    assert not outcome.ok
    assert outcome.is_terminal
    assert outcome.kind == "auth_revoked"
    assert outcome.message == "The API key was rejected. Check that it is correct and still active."
    assert outcome.detail == "401 Unauthorized"


def test_a_secret_echoed_by_the_provider_is_masked():
    outcome = run_connection_test(
        _ReasonSource(False, "GET https://x.test/?key=sk-live-abcdef failed"),
        credentials={"api_key": "sk-live-abcdef"},
        noun=SecretNoun("The API key", False),
    )
    assert outcome.kind == "unknown"
    assert "sk-live-abcdef" not in (outcome.detail or "")
    assert "***" in (outcome.detail or "")


def test_a_crashing_check_is_a_failed_test_not_an_error():
    outcome = run_connection_test(
        _CrashingSource(),
        credentials={"api_key": "sk-live-abcdef"},
        noun=SecretNoun("The API key", False),
    )
    assert not outcome.ok
    assert outcome.kind == "network"
    assert outcome.message == "Lodge could not reach the service. Check the address and try again."
    assert "sk-live-abcdef" not in (outcome.detail or "")


def test_a_passing_check_is_ok():
    assert run_connection_test(
        _ReasonSource(True), credentials={}, noun=SecretNoun("The API key", False)
    ).ok
    assert run_connection_test(
        _ClassifiedSource(None), credentials={}, noun=SecretNoun("The API key", False)
    ).ok


def test_nouns_come_from_the_spec_titles():
    spec = SourceRegistry.get("http_dataset").spec()
    assert secret_noun(spec, {"auth_type": "basic"}) == SecretNoun("The password", False)
    assert secret_noun(spec, {"auth_type": "bearer"}) == SecretNoun("The API key or token", False)
    assert secret_noun(spec, {}) == SecretNoun("The credentials", True)
    assert in_sentence("API key") == "API key"
    assert in_sentence("Header name") == "header name"
    assert (
        plain_error_message("auth_revoked", SecretNoun("The credentials", True))
        == "The credentials were rejected. Check that they are correct and still active."
    )
    noun = SecretNoun("The password", False)
    assert plain_error_message("unknown", noun) == "The last sync failed."
    assert plain_error_message(None, noun) is None


def test_http_dataset_declares_every_auth_scheme_against_its_schemas():
    spec = SourceRegistry.get("http_dataset").spec()
    assert spec.auth is not None
    assert tuple(spec.auth.schemes) == AUTH_TYPES
    config_keys = set(spec.config_schema["properties"])
    credential_keys = set(spec.credentials_schema["properties"])
    assert spec.auth.setting_keys() <= config_keys
    for scheme in spec.auth.schemes.values():
        assert set(scheme.credentials) <= credential_keys
    assert spec.required_credentials({}) == []
    assert spec.required_credentials({"auth_type": "bearer"}) == ["api_key"]
    assert spec.required_credentials({"auth_type": "basic"}) == ["password"]
    assert spec.required_auth_settings({"auth_type": "api_key_header"}) == ["auth_header_name"]
