from __future__ import annotations

import base64
import sys
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from backend.config import Settings
from backend.core.settings.config_secrets import SecretResolutionError, resolve_secret_reference
from backend.scripts.ops.ensure_secret_key import ensure_secret_key

pytestmark = pytest.mark.unit

_VALID_SECRET = "sentinel-secret-manager-settings-source-key-for-tests-only"


def _clear_lodge_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LODGE_SECRET_KEY", raising=False)
    monkeypatch.delenv("LODGE_SECRET_KEY_FILE", raising=False)
    monkeypatch.delenv("LODGE_SECRET_KEY_REF", raising=False)
    monkeypatch.delenv("LODGE_SECRET_KEY_DEFAULT_FILE", raising=False)


def test_secret_key_file_resolves_before_validation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    _clear_lodge_secret_env(monkeypatch)
    secret_file = tmp_path / "lodge-secret-key"
    secret_file.write_text(f"{_VALID_SECRET}\n", encoding="utf-8")
    monkeypatch.setenv("LODGE_SECRET_KEY_FILE", str(secret_file))

    cfg = Settings(_env_file=None)

    assert cfg.secret_key == _VALID_SECRET


def test_secret_key_ref_can_read_environment_indirection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_lodge_secret_env(monkeypatch)
    monkeypatch.setenv("BOOTSTRAP_LODGE_SECRET_KEY", _VALID_SECRET)
    monkeypatch.setenv("LODGE_SECRET_KEY_REF", "env:BOOTSTRAP_LODGE_SECRET_KEY")

    cfg = Settings(_env_file=None)

    assert cfg.secret_key == _VALID_SECRET


def test_dotenv_file_secret_ref_is_supported(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    _clear_lodge_secret_env(monkeypatch)
    secret_file = tmp_path / "lodge-secret-key"
    secret_file.write_text(_VALID_SECRET, encoding="utf-8")
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"LODGE_SECRET_KEY_FILE={secret_file}\n",
        encoding="utf-8",
    )

    cfg = Settings(_env_file=env_file)

    assert cfg.secret_key == _VALID_SECRET


def test_secret_sources_are_mutually_exclusive(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    _clear_lodge_secret_env(monkeypatch)
    secret_file = tmp_path / "lodge-secret-key"
    secret_file.write_text(_VALID_SECRET, encoding="utf-8")
    monkeypatch.setenv("LODGE_SECRET_KEY", _VALID_SECRET)
    monkeypatch.setenv("LODGE_SECRET_KEY_FILE", str(secret_file))

    with pytest.raises(SecretResolutionError) as exc:
        Settings(_env_file=None)

    assert "Set only one of LODGE_SECRET_KEY" in str(exc.value)
    assert _VALID_SECRET not in str(exc.value)


def test_blank_direct_value_yields_to_a_secret_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A copied .env.example leaves LODGE_SECRET_KEY blank next to a real _FILE."""
    _clear_lodge_secret_env(monkeypatch)
    secret_file = tmp_path / "lodge-secret-key"
    secret_file.write_text(_VALID_SECRET, encoding="utf-8")
    monkeypatch.setenv("LODGE_SECRET_KEY", "")
    monkeypatch.setenv("LODGE_SECRET_KEY_REF", "")
    monkeypatch.setenv("LODGE_SECRET_KEY_FILE", str(secret_file))

    assert Settings(_env_file=None).secret_key == _VALID_SECRET


def test_blank_only_sources_still_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_lodge_secret_env(monkeypatch)
    monkeypatch.setenv("LODGE_SECRET_KEY_FILE", "")
    with pytest.raises(SecretResolutionError):
        Settings(_env_file=None)

    monkeypatch.delenv("LODGE_SECRET_KEY_FILE")
    monkeypatch.setenv("LODGE_SECRET_KEY", "")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("explicit", ["direct", "file", "ref"])
def test_default_file_yields_to_every_explicit_source(
    monkeypatch: pytest.MonkeyPatch, tmp_path, explicit: str
) -> None:
    _clear_lodge_secret_env(monkeypatch)
    generated = tmp_path / "generated"
    generated.write_text("generated-" * 6, encoding="utf-8")
    monkeypatch.setenv("LODGE_SECRET_KEY_DEFAULT_FILE", str(generated))
    for name in ("LODGE_SECRET_KEY", "LODGE_SECRET_KEY_FILE", "LODGE_SECRET_KEY_REF"):
        monkeypatch.setenv(name, "")
    assert Settings(_env_file=None).secret_key == "generated-" * 6

    secret_file = tmp_path / "explicit"
    secret_file.write_text(_VALID_SECRET, encoding="utf-8")
    name, value = {
        "direct": ("LODGE_SECRET_KEY", _VALID_SECRET),
        "file": ("LODGE_SECRET_KEY_FILE", str(secret_file)),
        "ref": ("LODGE_SECRET_KEY_REF", f"file:{secret_file}"),
    }[explicit]
    monkeypatch.setenv(name, value)
    assert Settings(_env_file=None).secret_key == _VALID_SECRET


def test_ensure_secret_key_generates_once(tmp_path) -> None:
    path = tmp_path / "secret_key"
    env = {"LODGE_SECRET_KEY_DEFAULT_FILE": str(path), "LODGE_SECRET_KEY": ""}

    assert ensure_secret_key(env) is True
    key = path.read_text(encoding="utf-8")
    assert len(key) >= 64
    assert path.stat().st_mode & 0o777 == 0o400
    assert ensure_secret_key(env) is False
    assert path.read_text(encoding="utf-8") == key
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    "name", ["LODGE_SECRET_KEY", "LODGE_SECRET_KEY_FILE", "LODGE_SECRET_KEY_REF"]
)
def test_ensure_secret_key_leaves_an_explicit_key_alone(tmp_path, name: str) -> None:
    path = tmp_path / "secret_key"
    assert ensure_secret_key({"LODGE_SECRET_KEY_DEFAULT_FILE": str(path), name: "set"}) is False
    assert ensure_secret_key({}) is False
    assert not path.exists()


def test_ensure_secret_key_generates_the_realtime_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    _clear_lodge_secret_env(monkeypatch)
    for suffix in ("", "_FILE", "_REF"):
        monkeypatch.delenv(f"LODGE_REALTIME_SERVICE_TOKEN{suffix}", raising=False)
    monkeypatch.setenv("LODGE_SECRET_KEY", _VALID_SECRET)
    path = tmp_path / "token"
    env = {"LODGE_REALTIME_SERVICE_TOKEN_DEFAULT_FILE": str(path)}

    assert ensure_secret_key(env, "LODGE_REALTIME_SERVICE_TOKEN") is True
    monkeypatch.setenv("LODGE_REALTIME_SERVICE_TOKEN_DEFAULT_FILE", str(path))

    settings = Settings(_env_file=None)
    assert settings.realtime_service_token == path.read_text(encoding="utf-8")


def test_secret_file_paths_must_be_absolute(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_lodge_secret_env(monkeypatch)
    monkeypatch.setenv("LODGE_SECRET_KEY_FILE", "relative-secret")

    with pytest.raises(SecretResolutionError) as exc:
        Settings(_env_file=None)

    assert "absolute path" in str(exc.value)


def test_resolved_secret_validation_errors_do_not_echo_secret(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    _clear_lodge_secret_env(monkeypatch)
    secret_file = tmp_path / "short-secret"
    secret_file.write_text("do-not-echo-this-secret", encoding="utf-8")
    monkeypatch.setenv("LODGE_SECRET_KEY_FILE", str(secret_file))

    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None)

    assert "do-not-echo-this-secret" not in str(exc.value)
    assert "LODGE_SECRET_KEY" in str(exc.value)


def test_aws_secret_manager_ref_supports_json_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_lodge_secret_env(monkeypatch)

    class FakeSecretsManagerClient:
        def get_secret_value(self, *, SecretId: str) -> dict[str, str]:
            assert SecretId == "/lodge/acme/prod"
            return {"SecretString": f'{{"secret_key":"{_VALID_SECRET}"}}'}

    fake_boto3 = SimpleNamespace(
        client=lambda service_name: (
            FakeSecretsManagerClient() if service_name == "secretsmanager" else None
        )
    )
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    monkeypatch.setenv("LODGE_SECRET_KEY_REF", "aws-sm:/lodge/acme/prod#secret_key")

    cfg = Settings(_env_file=None)

    assert cfg.secret_key == _VALID_SECRET


def test_secret_binary_is_decoded_as_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    encoded = base64.b64encode(_VALID_SECRET.encode("utf-8")).decode("ascii")

    class FakeSecretsManagerClient:
        def get_secret_value(self, *, SecretId: str) -> dict[str, str]:
            assert SecretId == "binary-secret"
            return {"SecretBinary": encoded}

    fake_boto3 = SimpleNamespace(client=lambda service_name: FakeSecretsManagerClient())
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)

    assert resolve_secret_reference("aws-sm:binary-secret") == _VALID_SECRET


def test_gcp_secret_manager_ref_supports_project_env_and_json_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class FakePayload:
        data = f'{{"secret_key":"{_VALID_SECRET}"}}'.encode("utf-8")

    class FakeResponse:
        payload = FakePayload()

    class FakeSecretManagerClient:
        def access_secret_version(self, *, request: dict[str, str]) -> FakeResponse:
            calls.append(request["name"])
            return FakeResponse()

    fake_secretmanager = SimpleNamespace(
        SecretManagerServiceClient=lambda: FakeSecretManagerClient()
    )
    monkeypatch.setitem(
        sys.modules,
        "google.cloud",
        SimpleNamespace(secretmanager=fake_secretmanager),
    )
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "acme-prod")

    assert resolve_secret_reference("gcp-sm:lodge-secret#secret_key") == _VALID_SECRET
    assert calls == ["projects/acme-prod/secrets/lodge-secret/versions/latest"]


def test_vault_ref_supports_kv_v2_payloads(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeVaultClient:
        def __init__(self, *, url: str | None, token: str | None) -> None:
            assert url == "https://vault.example.com"
            assert token == "vault-bootstrap-token"

        def read(self, path: str) -> dict[str, dict[str, dict[str, str]]]:
            assert path == "secret/data/lodge/prod"
            return {
                "data": {
                    "data": {"secret_key": _VALID_SECRET},
                    "metadata": {"version": "1"},
                }
            }

    monkeypatch.setitem(
        sys.modules,
        "hvac",
        SimpleNamespace(Client=lambda **kwargs: FakeVaultClient(**kwargs)),
    )
    monkeypatch.setenv("VAULT_ADDR", "https://vault.example.com")
    monkeypatch.setenv("VAULT_TOKEN", "vault-bootstrap-token")

    assert resolve_secret_reference("vault:secret/data/lodge/prod#secret_key") == _VALID_SECRET
