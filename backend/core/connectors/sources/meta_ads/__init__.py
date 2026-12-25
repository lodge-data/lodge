"""Meta Ads campaigns, ad sets, ads, and daily performance insights as Lodge tables."""

from __future__ import annotations

from typing import Any, ClassVar

from backend.core.connectors.providers.meta_ads.client import (
    DEFAULT_INSIGHTS_LOOKBACK_DAYS,
    DEFAULT_OBJECTS,
    MAX_INSIGHTS_LOOKBACK_DAYS,
    META_ADS,
    OBJECTS,
    MetaAdsClient,
    normalize_ad_account_id,
)
from backend.core.connectors.providers.rest_api import TokenReader, unbound_token_reader
from backend.core.connectors.providers.rest_tables import KeyedTableSync, RestTableSource
from backend.core.connectors.sources.base import Source
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec, SetupGuide


@SourceRegistry.register
class MetaAdsSource(RestTableSource):
    connector_type = "meta_ads"
    api = META_ADS
    client_class = MetaAdsClient
    objects: ClassVar[dict[str, tuple[str, Any]]] = OBJECTS
    default_objects: ClassVar[list[str]] = DEFAULT_OBJECTS
    documentation_url = "https://developers.facebook.com/docs/marketing-apis/"
    objects_description = "Read selected Meta Ads tables for this ad account."
    SCOPE_FIELDS = ["ad_account_id", "objects", "insights_lookback_days"]
    setup_guide = SetupGuide(
        console_url="https://business.facebook.com/settings/system-users",
        console_label="Open Meta Business Settings",
        steps=[
            "Open Meta Business Settings, go to Users -> System Users, and select or create a "
            "System User assigned to your Ad Account.",
            "Generate a permanent System User Access Token with ads_read (and ads_management "
            "if you plan to approve campaign, budget, or pause writebacks from Lodge).",
            "Copy your Ad Account ID (for example act_123456789) from Ads Manager or Business "
            "Settings and paste both values below.",
            "Choose which tables to sync and how many days of daily ad-level insights to pull.",
            "The connection starts read-only. Enable individual writebacks (Campaign, AdSet, "
            "Ad, AdCreative) only when you want Lodge to pause, scale, or create ads after review.",
        ],
    )
    client: MetaAdsClient

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        self.ad_account_id = normalize_ad_account_id(config.get("ad_account_id"))
        lookback = config.get("insights_lookback_days", DEFAULT_INSIGHTS_LOOKBACK_DAYS)
        if (
            isinstance(lookback, bool)
            or not isinstance(lookback, int)
            or not 1 <= lookback <= MAX_INSIGHTS_LOOKBACK_DAYS
        ):
            raise ValueError(
                f"insights_lookback_days must be between 1 and {MAX_INSIGHTS_LOOKBACK_DAYS}."
            )
        self.insights_lookback_days = lookback
        Source.__init__(self, credentials, config)
        self.selected = self.selected_objects(config)
        self.client = MetaAdsClient(
            self.api,
            self.unbound_reader(credentials),
            ad_account_id=self.ad_account_id,
            insights_lookback_days=self.insights_lookback_days,
        )
        self.sync = KeyedTableSync(self.connector_type, self.api.display_name)

    def bound_reader(self, session_factory: Any, connector: Any) -> TokenReader:
        return unbound_token_reader(self.api, self.credentials)

    def bind_runtime(self, *, session_factory: Any, connector: Any) -> None:
        self.client.close()
        self.client = MetaAdsClient(
            self.api,
            self.bound_reader(session_factory, connector),
            ad_account_id=self.ad_account_id,
            insights_lookback_days=self.insights_lookback_days,
            connector_id=connector.id,
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
            session_factory=session_factory,
        )
        self.sync.session_factory, self.sync.connector = session_factory, connector

    def probe(self) -> None:
        self.client.account_info()

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name=cls.api.display_name,
            documentation_url=cls.documentation_url,
            supports_oauth=False,
            config_schema={
                "type": "object",
                "required": ["ad_account_id"],
                "properties": {
                    "ad_account_id": {
                        "type": "string",
                        "title": "Ad Account ID",
                        "description": (
                            "Meta Ad Account ID (e.g. act_123456789 or the numeric ID)."
                        ),
                        "pattern": r"^(?:act_)?[0-9]{1,32}$",
                    },
                    "objects": {
                        "type": "array",
                        "title": "Record types",
                        "items": {"type": "string", "enum": list(cls.objects)},
                        "default": cls.default_objects,
                        "description": cls.objects_description,
                    },
                    "insights_lookback_days": {
                        "type": "integer",
                        "title": "Daily insights lookback (days)",
                        "description": "How many days of daily ad-level metrics to sync.",
                        "default": DEFAULT_INSIGHTS_LOOKBACK_DAYS,
                        "minimum": 1,
                        "maximum": MAX_INSIGHTS_LOOKBACK_DAYS,
                    },
                },
            },
            credentials_schema={
                "type": "object",
                "title": "Authentication",
                "required": ["access_token"],
                "properties": {
                    "access_token": {
                        "type": "string",
                        "title": "System User Access Token",
                        "format": "password",
                        "description": (
                            "Meta Business Manager System User token with ads_read "
                            "(plus ads_management for writebacks)."
                        ),
                        SECRET_MARKER: True,
                    },
                },
            },
            setup_guide=cls.setup_guide,
        )
