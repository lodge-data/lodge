from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.auth_schemes import AuthSchemes
    from ..models.config_spec_config_schema import ConfigSpecConfigSchema
    from ..models.config_spec_credentials_schema import ConfigSpecCredentialsSchema
    from ..models.config_spec_features import ConfigSpecFeatures
    from ..models.config_spec_write_record_types_item import ConfigSpecWriteRecordTypesItem
    from ..models.setup_guide import SetupGuide


T = TypeVar("T", bound="ConfigSpec")


@_attrs_define
class ConfigSpec:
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

        Attributes:
            config_schema (ConfigSpecConfigSchema): JSON Schema (constrained subset, see module docstring) describing the
                connector's `config_json` shape. The admin form generator renders inputs from this.
            connector_type (str): Stable identifier matching the Source.connector_type class attribute.
            display_name (str): Human-readable name shown in the admin connector picker.
            api_key_alternative (bool | Unset): An OAuth source that also accepts the key in `credentials_schema`, for
                organizations that have not set up the provider's sign-in. Existing key connections keep working and keep their
                key editable. Default: False.
            auth (AuthSchemes | None | Unset): Sign-in schemes chosen by a config_json key, with the settings and
                credentials each needs. Unset when the source has one way to sign in.
            credentials_schema (ConfigSpecCredentialsSchema | Unset): JSON Schema describing the credentials payload. Fields
                requiring masking must set `x-lodge-secret: true`. OAuth-only connectors leave this empty — the OAuth flow
                handles credential capture.
            documentation_url (None | str | Unset): Operator-facing setup documentation. Optional but recommended.
            features (ConfigSpecFeatures | Unset): Connector capability flags surfaced to admin tooling.
            fixed_settings (list[str] | Unset): Config keys that say where the key is sent or who it signs in as. They
                change with the key or by signing in again, not with the other settings.
            handler_categories (list[str] | Unset): Handler categories this connector can emit directly.
            has_connection_setup (bool | Unset): Whether a saved connection may have remaining provider-side setup (GET
                /api/connectors/{id}/setup). Default: False.
            has_eligibility_check (bool | Unset): Whether an organization must be enabled before connecting (GET
                /api/connectors/types/{type}/eligibility). Default: False.
            oauth_provider_key (None | str | Unset): Key into backend.core.connectors.oauth.providers.OAUTH_PROVIDERS when
                `supports_oauth=True`. Defaults to `connector_type` when None.
            scope_fields (list[str] | Unset): Config keys that choose what a connection of this type reads, such as which
                entities, channels, feeds or streams. Filled from the source's `SCOPE_FIELDS`; pages that say what a connection
                reads show these.
            setup_guide (None | SetupGuide | Unset): Guided steps shown beside the connection form.
            supports_oauth (bool | Unset): Whether this source uses the generic OAuth dispatcher at
                /api/connectors/oauth/{type}/authorize. When True, the admin UI shows an 'Authorize' button instead of rendering
                credentials_schema. Default: False.
            write_record_types (list[ConfigSpecWriteRecordTypesItem] | Unset): Record types a connection of this type can
                create or update, each with its operations and the provider fields a write returns. Filled from the writer
                registry; empty for read-only connectors.
    """

    config_schema: ConfigSpecConfigSchema
    connector_type: str
    display_name: str
    api_key_alternative: bool | Unset = False
    auth: AuthSchemes | None | Unset = UNSET
    credentials_schema: ConfigSpecCredentialsSchema | Unset = UNSET
    documentation_url: None | str | Unset = UNSET
    features: ConfigSpecFeatures | Unset = UNSET
    fixed_settings: list[str] | Unset = UNSET
    handler_categories: list[str] | Unset = UNSET
    has_connection_setup: bool | Unset = False
    has_eligibility_check: bool | Unset = False
    oauth_provider_key: None | str | Unset = UNSET
    scope_fields: list[str] | Unset = UNSET
    setup_guide: None | SetupGuide | Unset = UNSET
    supports_oauth: bool | Unset = False
    write_record_types: list[ConfigSpecWriteRecordTypesItem] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.auth_schemes import AuthSchemes  # noqa: PLC0415
        from ..models.setup_guide import SetupGuide  # noqa: PLC0415

        config_schema = self.config_schema.to_dict()

        connector_type = self.connector_type

        display_name = self.display_name

        api_key_alternative = self.api_key_alternative

        auth: dict[str, Any] | None | Unset
        if isinstance(self.auth, Unset):
            auth = UNSET
        elif isinstance(self.auth, AuthSchemes):
            auth = self.auth.to_dict()
        else:
            auth = self.auth

        credentials_schema: dict[str, Any] | Unset = UNSET
        if not isinstance(self.credentials_schema, Unset):
            credentials_schema = self.credentials_schema.to_dict()

        documentation_url: None | str | Unset
        if isinstance(self.documentation_url, Unset):
            documentation_url = UNSET
        else:
            documentation_url = self.documentation_url

        features: dict[str, Any] | Unset = UNSET
        if not isinstance(self.features, Unset):
            features = self.features.to_dict()

        fixed_settings: list[str] | Unset = UNSET
        if not isinstance(self.fixed_settings, Unset):
            fixed_settings = self.fixed_settings

        handler_categories: list[str] | Unset = UNSET
        if not isinstance(self.handler_categories, Unset):
            handler_categories = self.handler_categories

        has_connection_setup = self.has_connection_setup

        has_eligibility_check = self.has_eligibility_check

        oauth_provider_key: None | str | Unset
        if isinstance(self.oauth_provider_key, Unset):
            oauth_provider_key = UNSET
        else:
            oauth_provider_key = self.oauth_provider_key

        scope_fields: list[str] | Unset = UNSET
        if not isinstance(self.scope_fields, Unset):
            scope_fields = self.scope_fields

        setup_guide: dict[str, Any] | None | Unset
        if isinstance(self.setup_guide, Unset):
            setup_guide = UNSET
        elif isinstance(self.setup_guide, SetupGuide):
            setup_guide = self.setup_guide.to_dict()
        else:
            setup_guide = self.setup_guide

        supports_oauth = self.supports_oauth

        write_record_types: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.write_record_types, Unset):
            write_record_types = []
            for write_record_types_item_data in self.write_record_types:
                write_record_types_item = write_record_types_item_data.to_dict()
                write_record_types.append(write_record_types_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "config_schema": config_schema,
                "connector_type": connector_type,
                "display_name": display_name,
            }
        )
        if api_key_alternative is not UNSET:
            field_dict["api_key_alternative"] = api_key_alternative
        if auth is not UNSET:
            field_dict["auth"] = auth
        if credentials_schema is not UNSET:
            field_dict["credentials_schema"] = credentials_schema
        if documentation_url is not UNSET:
            field_dict["documentation_url"] = documentation_url
        if features is not UNSET:
            field_dict["features"] = features
        if fixed_settings is not UNSET:
            field_dict["fixed_settings"] = fixed_settings
        if handler_categories is not UNSET:
            field_dict["handler_categories"] = handler_categories
        if has_connection_setup is not UNSET:
            field_dict["has_connection_setup"] = has_connection_setup
        if has_eligibility_check is not UNSET:
            field_dict["has_eligibility_check"] = has_eligibility_check
        if oauth_provider_key is not UNSET:
            field_dict["oauth_provider_key"] = oauth_provider_key
        if scope_fields is not UNSET:
            field_dict["scope_fields"] = scope_fields
        if setup_guide is not UNSET:
            field_dict["setup_guide"] = setup_guide
        if supports_oauth is not UNSET:
            field_dict["supports_oauth"] = supports_oauth
        if write_record_types is not UNSET:
            field_dict["write_record_types"] = write_record_types

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.auth_schemes import AuthSchemes  # noqa: PLC0415
        from ..models.config_spec_config_schema import ConfigSpecConfigSchema  # noqa: PLC0415
        from ..models.config_spec_credentials_schema import ConfigSpecCredentialsSchema  # noqa: PLC0415
        from ..models.config_spec_features import ConfigSpecFeatures  # noqa: PLC0415
        from ..models.config_spec_write_record_types_item import ConfigSpecWriteRecordTypesItem  # noqa: PLC0415
        from ..models.setup_guide import SetupGuide  # noqa: PLC0415

        d = dict(src_dict)
        config_schema = ConfigSpecConfigSchema.from_dict(d.pop("config_schema"))

        connector_type = d.pop("connector_type")

        display_name = d.pop("display_name")

        api_key_alternative = d.pop("api_key_alternative", UNSET)

        def _parse_auth(data: object) -> AuthSchemes | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                auth_type_0 = AuthSchemes.from_dict(data)

                return auth_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AuthSchemes | None | Unset, data)

        auth = _parse_auth(d.pop("auth", UNSET))

        _credentials_schema = d.pop("credentials_schema", UNSET)
        credentials_schema: ConfigSpecCredentialsSchema | Unset
        if isinstance(_credentials_schema, Unset):
            credentials_schema = UNSET
        else:
            credentials_schema = ConfigSpecCredentialsSchema.from_dict(_credentials_schema)

        def _parse_documentation_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        documentation_url = _parse_documentation_url(d.pop("documentation_url", UNSET))

        _features = d.pop("features", UNSET)
        features: ConfigSpecFeatures | Unset
        if isinstance(_features, Unset):
            features = UNSET
        else:
            features = ConfigSpecFeatures.from_dict(_features)

        fixed_settings = cast(list[str], d.pop("fixed_settings", UNSET))

        handler_categories = cast(list[str], d.pop("handler_categories", UNSET))

        has_connection_setup = d.pop("has_connection_setup", UNSET)

        has_eligibility_check = d.pop("has_eligibility_check", UNSET)

        def _parse_oauth_provider_key(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        oauth_provider_key = _parse_oauth_provider_key(d.pop("oauth_provider_key", UNSET))

        scope_fields = cast(list[str], d.pop("scope_fields", UNSET))

        def _parse_setup_guide(data: object) -> None | SetupGuide | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                setup_guide_type_0 = SetupGuide.from_dict(data)

                return setup_guide_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | SetupGuide | Unset, data)

        setup_guide = _parse_setup_guide(d.pop("setup_guide", UNSET))

        supports_oauth = d.pop("supports_oauth", UNSET)

        _write_record_types = d.pop("write_record_types", UNSET)
        write_record_types: list[ConfigSpecWriteRecordTypesItem] | Unset = UNSET
        if _write_record_types is not UNSET:
            write_record_types = []
            for write_record_types_item_data in _write_record_types:
                write_record_types_item = ConfigSpecWriteRecordTypesItem.from_dict(write_record_types_item_data)

                write_record_types.append(write_record_types_item)

        config_spec = cls(
            config_schema=config_schema,
            connector_type=connector_type,
            display_name=display_name,
            api_key_alternative=api_key_alternative,
            auth=auth,
            credentials_schema=credentials_schema,
            documentation_url=documentation_url,
            features=features,
            fixed_settings=fixed_settings,
            handler_categories=handler_categories,
            has_connection_setup=has_connection_setup,
            has_eligibility_check=has_eligibility_check,
            oauth_provider_key=oauth_provider_key,
            scope_fields=scope_fields,
            setup_guide=setup_guide,
            supports_oauth=supports_oauth,
            write_record_types=write_record_types,
        )

        config_spec.additional_properties = d
        return config_spec

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
