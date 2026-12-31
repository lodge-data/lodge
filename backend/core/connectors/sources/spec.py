"""ConfigSpec: source-declared metadata for the admin UI.

Each `Source` subclass returns a `ConfigSpec` from its `spec()`
classmethod. The `/api/connectors/types` endpoint surfaces every
registered source's spec, and the schema-driven admin form
renders fields from `config_schema` and `credentials_schema`.

The schemas use a constrained subset of JSON Schema, intentionally
small enough that the React form generator can handle every
possible spec without falling back to a free-form textarea. The
allowed shape is documented below; if you need a feature not in this
list, either reshape your spec or extend the renderer first.

Allowed JSON Schema features
============================

- `type`: one of `"string" | "number" | "integer" | "boolean" | "object" | "array"`
- For `string`:
  - `format`: `"email" | "date" | "uri" | "password"` (UI mask)
    or `"textarea"` for longer operator-authored text/templates
  - `enum`: list of allowed string values (renders as a select)
  - `minLength`, `maxLength`, `pattern`
  - `"x-lodge-secret": true` — REQUIRED on every credentials field
    the UI must mask. The `/api/connectors/types` response includes
    this marker so the form generator knows to use a `<input type=password>`.
- For `integer` / `number`: `minimum`, `maximum`, `default`
- For `array`: items must be `{"type": "string"}` with an optional
  string `enum` (no nested arrays or arrays of objects). Free arrays
  render as tags; enum arrays render as bounded multi-selects.
- For `object`: one level of nesting only. Used for grouped fields
  like Drive's `ingest` category map.
- `required`: top-level array of required field names
- `description`: human-readable hint shown beneath the field
- `title`: human-readable label (defaults to the field name in
  Title Case if absent)
- `default`: optional default value the form pre-fills
- `features["request_slicing"]`: optional standardized metadata for
  RequestPlanner-backed API connectors. The admin UI uses it to group
  stream selection, partition values, auto-discovery controls, and
  request caps without connector-specific frontend branches.

Anything outside this subset will fail the spec validator that runs
in the `test_connector_manifest_contract.py` test, which loads every registered
source's spec and walks both schemas asserting only the allowed keys
appear. Failing the test is the right outcome — the alternative is
silently breaking the admin form for that connector type.

Every registered connector must also expose at least one normal
operator surface after creation: editable `config_schema` fields or a
concrete sync preview. Credentials alone are not enough because they do
not give the Connectors page anything useful to show after setup.

Example spec for a hypothetical SFTP source::

    ConfigSpec(
        connector_type="sftp",
        display_name="SFTP",
        documentation_url="https://man.openbsd.org/sftp",
        config_schema={
            "type": "object",
            "required": ["host", "username", "remote_path"],
            "properties": {
                "host": {"type": "string", "format": "uri"},
                "port": {"type": "integer", "default": 22, "minimum": 1, "maximum": 65535},
                "username": {"type": "string"},
                "remote_path": {"type": "string", "default": "/"},
            },
        },
        credentials_schema={
            "type": "object",
            "required": ["password"],
            "properties": {
                "password": {
                    "type": "string",
                    "format": "password",
                    "x-lodge-secret": True,
                },
            },
        },
        supports_oauth=False,
    )
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from pydantic import BaseModel, Field

# Marker key the admin UI looks for to decide whether to mask a
# field's input. Documented as a constant so concrete sources don't
# stringly-type the key.
SECRET_MARKER = "x-lodge-secret"


# Shared per-category ingest mode schema. Every file source (Drive,
# OneDrive, future SharePoint/NAS/etc.) must offer the same set of
# categories and modes — they all flow into the same handler
# registry — so the schema is one source of truth here rather than
# duplicated per source. `register` saves the original bytes as a
# generic FileAsset for downstream parsing or promotion.
# Sources spread this into their `config_schema` and may add their own
# `description` for the per-source nuance.
FILE_INGEST_CATEGORY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "Per-category ingestion modes",
    "properties": {
        "documents": {"type": "string", "enum": ["off", "extract"]},
        "spreadsheets": {"type": "string", "enum": ["off", "tables"]},
        "images": {"type": "string", "enum": ["off", "register"]},
        "audio": {"type": "string", "enum": ["off", "register"]},
        "video": {"type": "string", "enum": ["off", "register"]},
        "other": {"type": "string", "enum": ["off", "register"]},
    },
}

FILE_INGEST_OVERRIDES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "Folder and source ingestion overrides",
    "properties": {
        "folders": {
            "type": "object",
            "description": "Folder path to partial per-category ingestion modes.",
        },
        "sources": {
            "type": "object",
            "description": "Provider source id/path to partial per-category ingestion modes.",
        },
    },
}

DOCUMENT_EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "Document extraction",
    "properties": {
        "engine": {
            "type": "string",
            "title": "Extraction engine",
            "enum": ["standard", "codex_vision"],
            "default": "standard",
            "description": (
                "Standard uses native parsers and OCR. Codex Vision reads rendered PDF "
                "pages with the configured ChatGPT Codex model."
            ),
        },
        "model": {
            "type": "string",
            "title": "Codex model",
            "default": "auto",
            "description": (
                "Auto selects the strongest available vision-capable Codex model. "
                "Connector setup lists the specific models available in this deployment."
            ),
        },
        "verification": {
            "type": "string",
            "title": "Visual verification",
            "enum": ["flagged", "all"],
            "default": "flagged",
            "description": ("Verify only pages Codex flags, or independently verify every page."),
        },
        "detail": {
            "type": "string",
            "title": "Image detail",
            "enum": ["high", "original"],
            "default": "original",
        },
        "dpi": {
            "type": "integer",
            "title": "Render resolution",
            "minimum": 150,
            "maximum": 400,
            "default": 300,
        },
        "parallel_pages": {
            "type": "integer",
            "title": "Parallel extraction tasks",
            "minimum": 1,
            "maximum": 16,
            "default": 4,
            "description": (
                "Maximum PDF pages transcribed concurrently across all documents "
                "in this connector sync."
            ),
        },
    },
}


class SetupGuide(BaseModel):
    """Plain-language steps that get a first-time user from zero to connected.

    Written for someone who has never opened the provider's admin pages: each
    step names where to click, what to copy, and which Lodge field it goes in.
    """

    console_url: Optional[str] = Field(
        default=None, description="Where in the provider the first step starts."
    )
    console_label: Optional[str] = Field(
        default=None, description='Link text, e.g. "Open the Twilio Console".'
    )
    steps: list[str] = Field(min_length=1, description="Ordered, one action per step.")


class AuthScheme(BaseModel):
    """What one way of signing in to a source needs from the person connecting it."""

    title: str = Field(..., description='How the choice reads to a person, e.g. "Bearer token".')
    settings: list[str] = Field(
        default_factory=list,
        description="Non-secret config_json keys this scheme requires, e.g. a header name.",
    )
    optional_settings: list[str] = Field(
        default_factory=list,
        description="Non-secret config_json keys this scheme can use but does not require.",
    )
    credentials: list[str] = Field(
        default_factory=list,
        description="credentials_schema keys this scheme requires.",
    )


class AuthSchemes(BaseModel):
    """How a source with several sign-in schemes picks one.

    `selector` is the config_json key holding the chosen scheme; `schemes` maps
    each of its values to what that scheme needs. Sources with one fixed way to
    sign in leave `ConfigSpec.auth` unset and rely on `credentials_schema.required`.
    """

    selector: str = Field(..., description="config_json key that names the scheme.")
    schemes: dict[str, AuthScheme] = Field(..., min_length=1)

    def scheme_for(self, config: dict[str, Any]) -> AuthScheme:
        """The scheme `config` selects; the first scheme is the default when unset."""
        chosen = config.get(self.selector)
        if isinstance(chosen, str) and chosen in self.schemes:
            return self.schemes[chosen]
        return self.schemes[next(iter(self.schemes))]

    def setting_keys(self) -> set[str]:
        """Every config_json key that belongs to sign-in, across all schemes."""
        keys = {self.selector}
        for scheme in self.schemes.values():
            keys.update(scheme.settings)
            keys.update(scheme.optional_settings)
        return keys


class ConfigSpec(BaseModel):
    """JSON Schema metadata declared by a `Source` subclass.

    Used by:
    - `/api/connectors/types` — listed for the admin UI
    - `/api/connectors/types/{type}` — single-source detail
    - the schema-driven form generator — renders inputs from
      `config_schema` and `credentials_schema`

    Why Pydantic over a plain dataclass: the spec is serialized
    directly into the API response without an intermediate adapter,
    and Pydantic's `model_dump()` handles the JSON Schema dict
    fields cleanly.
    """

    connector_type: str = Field(
        ...,
        description="Stable identifier matching the Source.connector_type class attribute.",
    )
    display_name: str = Field(
        ...,
        description="Human-readable name shown in the admin connector picker.",
    )
    documentation_url: Optional[str] = Field(
        default=None,
        description="Operator-facing setup documentation. Optional but recommended.",
    )
    config_schema: dict[str, Any] = Field(
        ...,
        description=(
            "JSON Schema (constrained subset, see module docstring) describing "
            "the connector's `config_json` shape. The admin form generator "
            "renders inputs from this."
        ),
    )
    credentials_schema: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}},
        description=(
            "JSON Schema describing the credentials payload. Fields requiring "
            "masking must set `x-lodge-secret: true`. OAuth-only connectors "
            "leave this empty — the OAuth flow handles credential capture."
        ),
    )
    supports_oauth: bool = Field(
        default=False,
        description=(
            "Whether this source uses the generic OAuth dispatcher at "
            "/api/connectors/oauth/{type}/authorize. When True, the admin UI "
            "shows an 'Authorize' button instead of rendering credentials_schema."
        ),
    )
    oauth_provider_key: Optional[str] = Field(
        default=None,
        description=(
            "Key into backend.core.connectors.oauth.providers.OAUTH_PROVIDERS "
            "when `supports_oauth=True`. Defaults to `connector_type` when None."
        ),
    )
    features: dict[str, Any] = Field(
        default_factory=dict,
        description="Connector capability flags surfaced to admin tooling.",
    )
    handler_categories: list[str] = Field(
        default_factory=list,
        description="Handler categories this connector can emit directly.",
    )
    setup_guide: Optional[SetupGuide] = Field(
        default=None,
        description="Guided steps shown beside the connection form.",
    )
    has_eligibility_check: bool = Field(
        default=False,
        description=(
            "Whether an organization must be enabled before connecting "
            "(GET /api/connectors/types/{type}/eligibility)."
        ),
    )
    has_connection_setup: bool = Field(
        default=False,
        description=(
            "Whether a saved connection may have remaining provider-side setup "
            "(GET /api/connectors/{id}/setup)."
        ),
    )
    auth: Optional[AuthSchemes] = Field(
        default=None,
        description=(
            "Sign-in schemes chosen by a config_json key, with the settings and "
            "credentials each needs. Unset when the source has one way to sign in."
        ),
    )
    api_key_alternative: bool = Field(
        default=False,
        description=(
            "An OAuth source that also accepts the key in `credentials_schema`, for "
            "organizations that have not set up the provider's sign-in. Existing key "
            "connections keep working and keep their key editable."
        ),
    )
    scope_fields: list[str] = Field(
        default_factory=list,
        description=(
            "Config keys that choose what a connection of this type reads, such as "
            "which entities, channels, feeds or streams. Filled from the source's "
            "`SCOPE_FIELDS`; pages that say what a connection reads show these."
        ),
    )
    fixed_settings: list[str] = Field(
        default_factory=list,
        description=(
            "Config keys that say where the key is sent or who it signs in as. They "
            "change with the key or by signing in again, not with the other settings."
        ),
    )
    write_record_types: list[dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "Record types a connection of this type can create or update, each with "
            "its operations and the provider fields a write returns. Filled from the "
            "writer registry; empty for read-only connectors."
        ),
    )

    def signs_in_with_provider(self, credentials: Mapping[str, Any] | None) -> bool:
        """Whether these stored credentials came from the provider's sign-in
        (reconnect to change them) rather than a key someone pasted."""
        if not self.supports_oauth:
            return False
        if not self.api_key_alternative:
            return True
        from backend.core.connectors.oauth.providers import is_provider_sign_in_credentials

        return is_provider_sign_in_credentials(credentials)

    def required_credentials(self, config: dict[str, Any]) -> list[str]:
        """Credential keys a connection with `config` cannot work without."""
        if self.auth is not None:
            return list(self.auth.scheme_for(config).credentials)
        return list(self.credentials_schema.get("required") or [])

    def required_auth_settings(self, config: dict[str, Any]) -> list[str]:
        """Non-secret sign-in settings `config`'s scheme cannot work without."""
        if self.auth is None:
            return []
        return list(self.auth.scheme_for(config).settings)


__all__ = [
    "DOCUMENT_EXTRACTION_SCHEMA",
    "FILE_INGEST_CATEGORY_SCHEMA",
    "SECRET_MARKER",
    "AuthScheme",
    "AuthSchemes",
    "ConfigSpec",
    "SetupGuide",
]
