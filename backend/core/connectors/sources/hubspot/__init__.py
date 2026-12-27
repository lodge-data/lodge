"""HubSpot CRM records as complete, keyed Lodge tables."""

from __future__ import annotations

from typing import Any

from backend.core.connectors.providers.hubspot.client import (
    DEFAULT_OBJECTS,
    HUBSPOT,
    OBJECTS,
    HubSpotClient,
)
from backend.core.connectors.providers.rest_tables import RestTableSource
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec, SetupGuide


@SourceRegistry.register
class HubSpotSource(RestTableSource):
    connector_type = "hubspot"
    api = HUBSPOT
    client_class = HubSpotClient
    objects = OBJECTS
    default_objects = DEFAULT_OBJECTS
    documentation_url = "https://developers.hubspot.com/docs/api-reference/crm-contacts-v3/guide"
    objects_description = "Read every selected CRM record, with all properties."
    setup_guide = SetupGuide(
        console_url="https://app.hubspot.com/",
        console_label="Open HubSpot",
        steps=[
            "Pick the HubSpot account first. Sign in to HubSpot with the Open HubSpot link. If "
            "you belong to several accounts, use the account name at the top right to switch to "
            "the one whose contacts, companies, and deals you want in Lodge.",
            "Make sure you can install apps or create keys there. In HubSpot, select the gear "
            "icon (Settings), then Users & Teams, then your name, and check that you are a Super "
            "Admin or have HubSpot Marketplace Access. If not, ask a Super Admin to connect.",
            "In Record types below, tick what Lodge should read. Contacts, companies, deals, and "
            "owners are ticked to start. Notes are optional.",
            "To connect with a Service Key instead of OAuth, open Development, then Keys, then "
            "Service Keys in HubSpot (or Legacy Apps for an existing private app), create a key "
            "with crm.objects.contacts.read, crm.objects.companies.read, crm.objects.deals.read, "
            "and crm.objects.owners.read (plus the matching .write scopes for approved writes), "
            "and paste the pat-... token here.",
            "If using Sign in with HubSpot, choose the same account on the consent screen. "
            "Lodge's app is not listed on the HubSpot Marketplace, so HubSpot shows an "
            "unverified-app warning. Tick the box that accepts it, then select Connect app.",
            "Back in Lodge, name the connection and choose who can use it. It starts read-only. "
            "To let Lodge change HubSpot, tick the specific writes you approve, such as Create "
            "Contact or Update Deal. Every write still waits for review before it is sent.",
            "To disconnect later, delete the Service Key in HubSpot or open the gear icon, then "
            "Integrations, then Connected Apps, open Lodge, and choose Actions, then Uninstall.",
        ],
    )
    client: HubSpotClient

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        token = credentials.get("access_token")
        if not isinstance(token, str) or not token.strip():
            raise ValueError("Enter a HubSpot service key or private app token.")

    def probe(self) -> None:
        self.client.account_details()

    @classmethod
    def spec(cls) -> ConfigSpec:
        return super().spec().model_copy(
            update={
                "api_key_alternative": True,
                "credentials_schema": {
                    "type": "object",
                    "required": ["access_token"],
                    "properties": {
                        "access_token": {
                            "type": "string",
                            "format": "password",
                            SECRET_MARKER: True,
                            "title": "Service key or private app token",
                            "description": (
                                "HubSpot Service Key (Development > Keys > Service Keys) or "
                                "legacy private app access token (pat-...)."
                            ),
                        }
                    },
                },
            }
        )
