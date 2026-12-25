"""Runtime secret resolution for environment-backed settings.

The settings model still owns validation. This module only resolves explicit
``LODGE_<SETTING>_FILE`` and ``LODGE_<SETTING>_REF`` indirections into the raw
value Pydantic should validate.

``LODGE_<SETTING>_DEFAULT_FILE`` names a fallback a deployment supplies itself,
such as the key the core Compose stack generates on first boot. It is read only
when the operator configured none of the other three.
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource
from pydantic_settings.sources import EnvSettingsSource

_MAX_SECRET_FILE_BYTES = 1024 * 1024
_MISSING = object()


class SecretResolutionError(ValueError):
    """Raised when a configured secret indirection cannot be resolved."""


class SecretReferenceSettingsSource(EnvSettingsSource):
    """Resolve ``_FILE`` and ``_REF`` settings before normal env parsing.

    Pydantic's regular env and dotenv sources still handle direct values. This
    source only contributes values for explicit indirections, and it fails fast
    when an operator configures more than one source for the same setting.
    """

    def __init__(
        self,
        settings_cls: type[BaseSettings],
        *,
        env_settings: Any,
        dotenv_settings: Any,
    ) -> None:
        super().__init__(settings_cls)
        self.env_vars = {
            **dict(dotenv_settings.env_vars),
            **dict(env_settings.env_vars),
        }

    def __call__(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        for field_name, field in self.settings_cls.model_fields.items():
            if field_name in self.current_state:
                continue
            resolved = self._resolve_field(field_name, field)
            if resolved is not None:
                field_key, value, value_is_complex = resolved
                data[field_key] = self.prepare_field_value(
                    field_key,
                    field,
                    value,
                    value_is_complex,
                )
        return data

    def _resolve_field(self, field_name: str, field: FieldInfo) -> tuple[str, str, bool] | None:
        for field_key, env_name, value_is_complex in self._extract_field_info(
            field,
            field_name,
        ):
            direct_name = env_name
            file_name = f"{env_name}_file"
            ref_name = f"{env_name}_ref"
            default_file_name = f"{env_name}_default_file"

            direct = self._env_get(direct_name)
            file_path = self._env_get(file_name)
            ref = self._env_get(ref_name)
            default_file = self._env_get(default_file_name)

            # A copied .env.example and Compose's ``${NAME:-}`` both set blank
            # variables. A blank one yields to any source that has a value, and
            # still fails when it is the only one configured.
            if not all(_is_blank(value) for value in (direct, file_path, ref, default_file)):
                direct, file_path, ref = (
                    _MISSING if _is_blank(value) else value for value in (direct, file_path, ref)
                )

            configured = [
                name
                for name, value in (
                    (direct_name, direct),
                    (file_name, file_path),
                    (ref_name, ref),
                )
                if value is not _MISSING
            ]
            if len(configured) > 1:
                raise SecretResolutionError(
                    f"{self._display_name(direct_name)} has multiple configured "
                    "sources. Set only one of "
                    f"{self._display_name(direct_name)}, "
                    f"{self._display_name(file_name)}, or "
                    f"{self._display_name(ref_name)}."
                )
            if not configured and not _is_blank(default_file):
                file_name, file_path = default_file_name, default_file
            if file_path is not _MISSING:
                file_display_name = self._display_name(file_name)
                return (
                    field_key,
                    read_secret_file(
                        self._configured_text(file_path, setting_name=file_display_name),
                        setting_name=file_display_name,
                    ),
                    value_is_complex,
                )
            if ref is not _MISSING:
                ref_display_name = self._display_name(ref_name)
                return (
                    field_key,
                    resolve_secret_reference(
                        self._configured_text(ref, setting_name=ref_display_name),
                        setting_name=ref_display_name,
                    ),
                    value_is_complex,
                )
        return None

    def _env_get(self, name: str) -> str | None | object:
        if name in self.env_vars:
            return self.env_vars[name]
        return _MISSING

    def _display_name(self, env_name: str) -> str:
        if self.case_sensitive:
            return env_name
        return env_name.upper()

    def _configured_text(self, value: str | None | object, *, setting_name: str) -> str:
        if value is None:
            raise SecretResolutionError(f"{setting_name} is set but empty.")
        return str(value)


class SecretReferenceDotEnvSettingsSource(PydanticBaseSettingsSource):
    """Filter resolved ``_FILE``/``_REF`` keys out of Pydantic's dotenv source."""

    def __init__(
        self,
        settings_cls: type[BaseSettings],
        *,
        dotenv_settings: PydanticBaseSettingsSource,
    ) -> None:
        super().__init__(settings_cls)
        self._dotenv_settings = dotenv_settings
        self._indirection_names = _known_indirection_env_names(settings_cls)

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return self._dotenv_settings.get_field_value(field, field_name)

    def __call__(self) -> dict[str, Any]:
        data = self._dotenv_settings()
        return {key: value for key, value in data.items() if key not in self._indirection_names}


def _is_blank(value: str | None | object) -> bool:
    return value is _MISSING or value is None or not str(value).strip()


def read_secret_file(path_value: str, *, setting_name: str = "secret file") -> str:
    """Read a Docker/Kubernetes-style secret file safely."""

    path_text = path_value.strip()
    if not path_text:
        raise SecretResolutionError(f"{setting_name} is set but empty.")

    path = Path(path_text).expanduser()
    if not path.is_absolute():
        raise SecretResolutionError(f"{setting_name} must be an absolute path.")
    if not path.is_file():
        raise SecretResolutionError(f"{setting_name} does not point to a readable file.")

    try:
        stat = path.stat()
    except OSError as exc:
        raise SecretResolutionError(f"{setting_name} could not be inspected.") from exc
    if stat.st_size > _MAX_SECRET_FILE_BYTES:
        raise SecretResolutionError(
            f"{setting_name} is larger than {_MAX_SECRET_FILE_BYTES} bytes."
        )

    try:
        secret_bytes = path.read_bytes()
    except OSError as exc:
        raise SecretResolutionError(f"{setting_name} could not be read.") from exc
    try:
        return secret_bytes.decode("utf-8").rstrip("\r\n")
    except UnicodeDecodeError as exc:
        raise SecretResolutionError(f"{setting_name} must contain UTF-8 text.") from exc


def resolve_secret_reference(ref: str, *, setting_name: str = "secret ref") -> str:
    """Resolve a ``backend:identifier`` secret reference."""

    ref_text = ref.strip()
    if not ref_text:
        raise SecretResolutionError(f"{setting_name} is set but empty.")

    backend, sep, body = ref_text.partition(":")
    if not sep or not backend:
        raise SecretResolutionError(f"{setting_name} must use backend:identifier syntax.")

    backend_key = backend.strip().lower()
    if backend_key == "env":
        return _resolve_env_ref(body, setting_name=setting_name)
    if backend_key == "file":
        path_value, json_key = _split_ref_fragment(body)
        value = read_secret_file(path_value, setting_name=setting_name)
        return _extract_json_key(value, json_key, setting_name=setting_name)
    if backend_key in {"aws-sm", "aws-secretsmanager", "aws-secrets-manager"}:
        return _resolve_aws_secret(body, setting_name=setting_name)
    if backend_key in {"gcp-sm", "gcp-secretmanager", "gcp-secret-manager"}:
        return _resolve_gcp_secret(body, setting_name=setting_name)
    if backend_key == "vault":
        return _resolve_vault_secret(body, setting_name=setting_name)

    raise SecretResolutionError(
        f"{setting_name} uses unsupported backend {backend!r}. Supported "
        "backends are env, file, aws-sm, gcp-sm, and vault."
    )


def _resolve_env_ref(ref_body: str, *, setting_name: str) -> str:
    env_name, json_key = _split_ref_fragment(ref_body)
    env_name = env_name.strip()
    if not env_name:
        raise SecretResolutionError(f"{setting_name} must name an environment variable.")
    if env_name not in os.environ:
        raise SecretResolutionError(f"{setting_name} references an unset environment variable.")
    return _extract_json_key(os.environ[env_name], json_key, setting_name=setting_name)


def _resolve_aws_secret(ref_body: str, *, setting_name: str) -> str:
    secret_id, json_key = _split_ref_fragment(ref_body)
    secret_id = secret_id.strip()
    if not secret_id:
        raise SecretResolutionError(f"{setting_name} must name an AWS secret id.")

    try:
        import boto3  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - boto3 is in the prod image.
        raise SecretResolutionError(
            f"{setting_name} requires boto3 to resolve AWS Secrets Manager refs."
        ) from exc

    try:
        response = boto3.client("secretsmanager").get_secret_value(SecretId=secret_id)
    except Exception as exc:  # noqa: BLE001 - boto3 raises several SDK exceptions.
        raise SecretResolutionError(
            f"{setting_name} could not be resolved from AWS Secrets Manager."
        ) from exc

    if response.get("SecretString") is not None:
        value = str(response["SecretString"])
    elif response.get("SecretBinary") is not None:
        value = _decode_secret_binary(response["SecretBinary"], setting_name=setting_name)
    else:
        raise SecretResolutionError(
            f"{setting_name} resolved an AWS secret with no SecretString or SecretBinary."
        )
    return _extract_json_key(value, json_key, setting_name=setting_name)


def _resolve_gcp_secret(ref_body: str, *, setting_name: str) -> str:
    secret_name, json_key = _split_ref_fragment(ref_body)
    secret_name = secret_name.strip()
    if not secret_name:
        raise SecretResolutionError(f"{setting_name} must name a GCP secret.")

    if not secret_name.startswith("projects/"):
        project_id = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCP_PROJECT")
        if not project_id:
            raise SecretResolutionError(
                f"{setting_name} must use projects/<project>/secrets/<name> or set "
                "GOOGLE_CLOUD_PROJECT."
            )
        secret_name = f"projects/{project_id}/secrets/{secret_name}"
    if "/versions/" not in secret_name:
        secret_name = f"{secret_name}/versions/latest"

    try:
        from google.cloud import secretmanager  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SecretResolutionError(
            f"{setting_name} requires google-cloud-secret-manager for GCP refs."
        ) from exc

    try:
        client = secretmanager.SecretManagerServiceClient()
        response = client.access_secret_version(request={"name": secret_name})
    except Exception as exc:  # noqa: BLE001 - provider SDK exceptions vary.
        raise SecretResolutionError(
            f"{setting_name} could not be resolved from Google Secret Manager."
        ) from exc

    value = response.payload.data.decode("utf-8")
    return _extract_json_key(value, json_key, setting_name=setting_name)


def _resolve_vault_secret(ref_body: str, *, setting_name: str) -> str:
    path, json_key = _split_ref_fragment(ref_body)
    path = path.strip()
    if not path:
        raise SecretResolutionError(f"{setting_name} must name a Vault path.")

    try:
        import hvac  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SecretResolutionError(f"{setting_name} requires hvac to resolve Vault refs.") from exc

    try:
        client = hvac.Client(
            url=os.environ.get("VAULT_ADDR"),
            token=os.environ.get("VAULT_TOKEN"),
        )
        response = client.read(path)
    except Exception as exc:  # noqa: BLE001 - provider SDK exceptions vary.
        raise SecretResolutionError(f"{setting_name} could not be resolved from Vault.") from exc
    if not response:
        raise SecretResolutionError(f"{setting_name} resolved no Vault secret.")

    payload = response.get("data")
    if (
        isinstance(payload, Mapping)
        and isinstance(payload.get("data"), Mapping)
        and isinstance(payload.get("metadata"), Mapping)
    ):
        payload = payload["data"]

    if json_key:
        value = _extract_mapping_key(payload, json_key, setting_name=setting_name)
        return _stringify_secret_value(value, setting_name=setting_name)
    if isinstance(payload, Mapping) and len(payload) == 1:
        return _stringify_secret_value(next(iter(payload.values())), setting_name=setting_name)
    raise SecretResolutionError(
        f"{setting_name} must include #key for Vault secrets with multiple values."
    )


def _split_ref_fragment(ref_body: str) -> tuple[str, str]:
    body, sep, fragment = ref_body.partition("#")
    return body, fragment if sep else ""


def _extract_json_key(value: str, key_path: str, *, setting_name: str) -> str:
    if not key_path:
        return value
    try:
        payload = json.loads(value)
    except json.JSONDecodeError as exc:
        raise SecretResolutionError(
            f"{setting_name} requested #{key_path}, but the resolved secret is not JSON."
        ) from exc
    selected = _extract_mapping_key(payload, key_path, setting_name=setting_name)
    return _stringify_secret_value(selected, setting_name=setting_name)


def _extract_mapping_key(payload: Any, key_path: str, *, setting_name: str) -> Any:
    current = payload
    for part in key_path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            raise SecretResolutionError(
                f"{setting_name} requested missing secret key path #{key_path}."
            )
        current = current[part]
    return current


def _stringify_secret_value(value: Any, *, setting_name: str) -> str:
    if value is None:
        raise SecretResolutionError(f"{setting_name} resolved to null.")
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    return json.dumps(value, separators=(",", ":"))


def _decode_secret_binary(value: Any, *, setting_name: str) -> str:
    try:
        if isinstance(value, str):
            raw = base64.b64decode(value)
        else:
            raw = bytes(value)
        return raw.decode("utf-8")
    except Exception as exc:  # noqa: BLE001 - keep provider payload details hidden.
        raise SecretResolutionError(
            f"{setting_name} resolved binary data that is not UTF-8 text."
        ) from exc


def _known_indirection_env_names(settings_cls: type[BaseSettings]) -> set[str]:
    source = EnvSettingsSource(settings_cls)
    names: set[str] = set()
    for field_name, field in settings_cls.model_fields.items():
        for _, env_name, _ in source._extract_field_info(field, field_name):
            names.add(f"{env_name}_file")
            names.add(f"{env_name}_ref")
            names.add(f"{env_name}_default_file")
    return names


__all__ = [
    "SecretReferenceDotEnvSettingsSource",
    "SecretReferenceSettingsSource",
    "SecretResolutionError",
    "read_secret_file",
    "resolve_secret_reference",
]
