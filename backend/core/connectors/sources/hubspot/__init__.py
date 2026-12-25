"""HubSpot CRM records as complete, keyed Lodge tables."""

from __future__ import annotations

from backend.core.connectors.providers.hubspot.client import (
    DEFAULT_OBJECTS,
    HUBSPOT,
    OBJECTS,
    HubSpotClient,
)
from backend.core.connectors.providers.rest_tables import RestTableSource
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SetupGuide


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
            "Make sure you can install apps there. In HubSpot, select the gear icon (Settings), "
            "then Users & Teams, then your name, and check that you are a Super Admin or have "
            "HubSpot Marketplace Access. If not, ask a Super Admin to sign in here instead.",
            "In Record types below, tick what Lodge should read. Contacts, companies, deals, and "
            "owners are ticked to start. Notes are optional.",
            "Select Sign in with HubSpot. HubSpot asks which account to connect, so choose the "
            "same one. Its consent screen lists what Lodge receives: view and edit contacts, "
            "companies, and deals, and view owners. Lodge's app is not listed on the HubSpot "
            "Marketplace, so HubSpot shows an unverified-app warning. Tick the box that "
            "accepts it, then select Connect app.",
            "Back in Lodge, name the connection and choose who can use it. It starts read-only. "
            "To let Lodge change HubSpot, tick the specific writes you approve, such as Create "
            "Contact or Update Deal. Every write still waits for review before it is sent.",
            "To disconnect later, open HubSpot, select the gear icon, then Integrations, then "
            "Connected Apps, open Lodge, and choose Actions, then Uninstall.",
        ],
    )
    client: HubSpotClient

    def probe(self) -> None:
        self.client.account_details()
