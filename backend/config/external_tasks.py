"""Deployment-owned external task endpoint configuration."""

from __future__ import annotations

from urllib.parse import urlparse

from pydantic import BaseModel, Field, SecretStr, field_validator


class ExternalTaskEndpoint(BaseModel):
    """One authenticated task endpoint selected by a public endpoint id."""

    url: str
    token: SecretStr
    max_input_bytes: int = Field(default=512 * 1024 * 1024, ge=1, le=16 * 1024 * 1024 * 1024)
    max_output_bytes: int = Field(default=512 * 1024 * 1024, ge=1, le=16 * 1024 * 1024 * 1024)
    artifact_transfer_timeout_seconds: float = Field(default=300, ge=10, le=3600)

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        normalized = value.rstrip("/")
        parsed = urlparse(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("external task URL must be an absolute HTTP(S) URL")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("external task URL cannot contain credentials, query, or fragment")
        if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("non-local external task endpoints must use HTTPS")
        return normalized

    @field_validator("token")
    @classmethod
    def _validate_token(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("external task tokens must contain at least 32 characters")
        return value


class ExternalTaskSettings(BaseModel):
    external_task_endpoints: dict[str, ExternalTaskEndpoint] = Field(default_factory=dict)

    @field_validator("external_task_endpoints")
    @classmethod
    def _validate_endpoint_ids(
        cls, value: dict[str, ExternalTaskEndpoint]
    ) -> dict[str, ExternalTaskEndpoint]:
        for endpoint_id in value:
            if (
                not endpoint_id
                or len(endpoint_id) > 64
                or not all(
                    character.isalnum() or character in {"-", "_"} for character in endpoint_id
                )
            ):
                raise ValueError(f"invalid external task endpoint id {endpoint_id!r}")
        return value


__all__ = ["ExternalTaskEndpoint", "ExternalTaskSettings"]
