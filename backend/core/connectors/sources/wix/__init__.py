"""Wix Stores orders, line items, products, inventory, collections, and coupons."""

from __future__ import annotations

from typing import Any, ClassVar

from backend.core.connectors.providers.rest_api import TokenReader
from backend.core.connectors.providers.rest_tables import KeyedTableSync, RestTableSource
from backend.core.connectors.providers.wix.client import (
    DEFAULT_OBJECTS,
    OBJECTS,
    WIX,
    WixClient,
    validate_site_id,
)
from backend.core.connectors.sources.base import Source
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec, SetupGuide


def _api_key_reader(credentials: dict[str, Any]) -> TokenReader:
    def _read(_action: str) -> str:
        key = credentials.get("api_key")
        if not isinstance(key, str) or not key.strip():
            raise WIX.fail(
                "Reconnect Wix Stores: the connection has no API key.",
                kind=ConnectorErrorKind.AUTH_REVOKED,
            )
        return key.strip()

    return _read


@SourceRegistry.register
class WixSource(RestTableSource):
    connector_type = "wix"
    api = WIX
    client_class = WixClient
    objects: ClassVar[dict[str, tuple[str, Any]]] = OBJECTS
    default_objects: ClassVar[list[str]] = DEFAULT_OBJECTS
    documentation_url = "https://dev.wix.com/docs/rest/business-solutions/stores/introduction"
    objects_description = "Read selected Wix eCommerce and Stores tables for this site."
    SCOPE_FIELDS = ["site_id", "objects"]
    setup_guide = SetupGuide(
        console_url="https://manage.wix.com/account/api-keys",
        console_label="Open Wix API Keys",
        steps=[
            "Open Wix Account Settings -> API Keys and generate an API key with Wix Stores "
            "and Wix eCommerce read permissions (add write permissions if you want Lodge to "
            "update products, inventory, order tracking, or coupons after review).",
            "Copy your Wix Site ID (UUID from your Wix dashboard URL or Site Settings) and "
            "paste both values below.",
            "Choose which store tables to sync (Orders, Order Items, Products, and Inventory "
            "are enabled by default).",
            "The connection starts read-only. Grant individual writebacks (Product, Inventory, "
            "OrderFulfillment, Coupon) only for the actions you approve.",
        ],
    )
    client: WixClient

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        self.site_id = validate_site_id(config.get("site_id"))
        Source.__init__(self, credentials, config)
        self.selected = self.selected_objects(config)
        self.client = WixClient(
            self.api,
            _api_key_reader(credentials),
            site_id=self.site_id,
        )
        self.sync = KeyedTableSync(self.connector_type, self.api.display_name)

    def bind_runtime(self, *, session_factory: Any, connector: Any) -> None:
        self.client.close()
        self.client = WixClient(
            self.api,
            _api_key_reader(self.credentials),
            site_id=self.site_id,
            connector_id=connector.id,
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
            session_factory=session_factory,
        )
        self.sync.session_factory, self.sync.connector = session_factory, connector

    def probe(self) -> None:
        self.client.probe_store()

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name=cls.api.display_name,
            documentation_url=cls.documentation_url,
            supports_oauth=False,
            config_schema={
                "type": "object",
                "required": ["site_id"],
                "properties": {
                    "site_id": {
                        "type": "string",
                        "title": "Wix Site ID",
                        "description": "UUID of the Wix site to sync.",
                        "pattern": (
                            r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
                        ),
                    },
                    "objects": {
                        "type": "array",
                        "title": "Record types",
                        "items": {"type": "string", "enum": list(cls.objects)},
                        "default": cls.default_objects,
                        "description": cls.objects_description,
                    },
                },
            },
            credentials_schema={
                "type": "object",
                "title": "Authentication",
                "required": ["api_key"],
                "properties": {
                    "api_key": {
                        "type": "string",
                        "title": "Wix API Key",
                        "format": "password",
                        "description": (
                            "Wix Account API Key with Wix Stores and Wix eCommerce permissions."
                        ),
                        SECRET_MARKER: True,
                    },
                },
            },
            setup_guide=cls.setup_guide,
        )
