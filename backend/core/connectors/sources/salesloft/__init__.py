"""Salesloft records as complete, keyed Lodge tables."""

from __future__ import annotations

from backend.core.connectors.providers.rest_tables import RestTableSource
from backend.core.connectors.providers.salesloft.client import (
    DEFAULT_OBJECTS,
    OBJECTS,
    SALESLOFT,
    SalesloftClient,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SetupGuide


@SourceRegistry.register
class SalesloftSource(RestTableSource):
    connector_type = "salesloft"
    api = SALESLOFT
    client_class = SalesloftClient
    objects = OBJECTS
    default_objects = DEFAULT_OBJECTS
    documentation_url = "https://developers.salesloft.com/docs/api/"
    objects_description = "Read every selected Salesloft record."
    setup_guide = SetupGuide(
        console_url="https://app.salesloft.com/",
        console_label="Open Salesloft",
        steps=[
            "Sign in to Salesloft with the Open Salesloft link, using the user whose view of "
            "Salesloft Lodge should have. Lodge can only read and change what that user can. A "
            "team admin lets Lodge see the whole team's people and cadences. A standard user "
            "limits Lodge to that user's own records.",
            "In Record types below, tick what Lodge should read. People, accounts, cadences, "
            "and cadence memberships are ticked to start. Email and call activities are optional.",
            "Select Sign in with Salesloft and then Allow on Salesloft's consent screen. Lodge "
            "receives the access that your organization's Salesloft administrator gave the Lodge "
            "app (people and cadences read and write, accounts and activities read).",
            "To find a cadence's id for a write, open Cadences in Salesloft and open the cadence. "
            "The number at the end of the page address is its id, for example 12345.",
            "Back in Lodge, name the connection and choose who can use it. It starts read-only. "
            "Tick the specific writes you approve: Create or Update Person, Add to cadence, and "
            "Remove from cadence. Every write still waits for review before it is sent.",
            "To stop outreach to someone, remove them from the cadence (Salesloft keeps the "
            "history) or update the person with do_not_contact set to true. Salesloft's public "
            "API cannot pause a person inside a cadence, so Lodge does not offer a pause.",
            "To disconnect later, open Salesloft, select your profile, then Settings, then "
            "Connected Apps, and remove Lodge.",
        ],
    )
    client: SalesloftClient

    def probe(self) -> None:
        self.client.me()
