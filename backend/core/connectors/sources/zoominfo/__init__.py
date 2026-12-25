"""ZoomInfo saved searches and enriched contacts as keyed Lodge tables.

Searches are free and return no emails or phone numbers, so each sync runs the
configured searches and lands their matches. Contact details arrive only through
the separate, approved ``Contact enrich`` write, which spends ZoomInfo credits.
A sync never enriches anything, and the Enriched Contacts table is built from
the enrichments Lodge already holds receipts for.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import timezone
from typing import Any, ClassVar

from sqlmodel import col, select

from backend.core.connectors.providers.rest_api import TokenReader
from backend.core.connectors.providers.rest_tables import (
    KeyedTableStream,
    RestTableSource,
    preview,
)
from backend.core.connectors.providers.zoominfo.auth import ZoomInfoTokens, credential_problem
from backend.core.connectors.providers.zoominfo.client import ZOOMINFO, ZoomInfoClient
from backend.core.connectors.providers.zoominfo.searches import SearchDefinition, parse_searches
from backend.core.connectors.providers.zoominfo.writeback import (
    CONTACT,
    DEFAULT_LIMIT,
    ENRICH,
    MAX_LIMIT,
)
from backend.core.connectors.sources.base import Stream
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec, SetupGuide
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt

ENRICHED = "enriched_contacts"
ENRICHED_LABEL = "Enriched Contacts"

SEARCH_EXAMPLE = (
    '[{"name": "Directors in Madison", "type": "contact", "filters": '
    '{"managementLevel": "directors", "zipCode": "53703", "zipCodeRadiusMiles": "25"}}]'
)


def enriched_contact_rows(session: Any, connector: Any, account: str) -> list[dict[str, Any]]:
    """Every contact this ZoomInfo account has redeemed through Lodge, one row per contact."""
    with selected_branch_scope(None):
        receipts = session.exec(
            select(ConnectorWritebackReceipt)
            .where(
                ConnectorWritebackReceipt.project_id == connector.project_id,
                ConnectorWritebackReceipt.tenant_id == connector.tenant_id,
                ConnectorWritebackReceipt.request["record_type"].astext == CONTACT,
                ConnectorWritebackReceipt.request["operation"].astext == ENRICH,
            )
            .order_by(col(ConnectorWritebackReceipt.updated_at))
        ).all()
    rows: dict[str, dict[str, Any]] = {}
    for receipt in receipts:
        request, response = receipt.request, receipt.response or {}
        # Single-contact receipts are the unit of spend; batch receipts repeat them.
        if (
            request.get("record_type") != CONTACT
            or request.get("operation") != ENRICH
            or "person_id" not in (request.get("record") or {})
            or response.get("account") != account
            or not response.get("matched")
        ):
            continue
        contact = response["contact"]
        person_id = response["person_id"]
        rows[person_id] = {
            **contact,
            "id": person_id,
            "enrichedAt": receipt.updated_at.astimezone(timezone.utc).isoformat(),
        }
    return list(rows.values())


@SourceRegistry.register
class ZoomInfoSource(RestTableSource):
    connector_type = "zoominfo"
    api = ZOOMINFO
    client_class = ZoomInfoClient
    objects: ClassVar[dict[str, tuple[str, Any]]] = {ENRICHED: (ENRICHED_LABEL, None)}
    default_objects: ClassVar[list[str]] = [ENRICHED]
    documentation_url = "https://api-docs.zoominfo.com/"
    objects_description = ""
    SCOPE_FIELDS = ["searches"]
    client: ZoomInfoClient

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        problem = credential_problem(credentials)
        if problem:
            raise ValueError(problem)
        self.searches = parse_searches(config.get("searches"))
        super().__init__(credentials, config)

    @classmethod
    def selected_objects(cls, config: dict[str, Any]) -> list[str]:
        return [search.stream for search in parse_searches(config.get("searches"))] + [ENRICHED]

    @classmethod
    def unbound_reader(cls, credentials: dict[str, Any]) -> TokenReader:
        return ZoomInfoTokens(ZOOMINFO, lambda _action: credentials)

    def bound_reader(self, session_factory: Any, connector: Any) -> TokenReader:
        # The runtime already released these credentials for this sync.
        return ZoomInfoTokens(ZOOMINFO, lambda _action: self.credentials)

    def probe(self) -> None:
        self.client.usage()

    @property
    def account(self) -> str:
        return f"zoominfo:{str(self.credentials.get('username') or '').strip().lower()}"

    def _labels(self) -> dict[str, tuple[str, SearchDefinition | None]]:
        labels: dict[str, tuple[str, SearchDefinition | None]] = {
            search.stream: (search.label, search) for search in self.searches
        }
        labels[ENRICHED] = (ENRICHED_LABEL, None)
        return labels

    async def _pages(self, name: str) -> AsyncIterator[list[dict[str, Any]]]:
        _, search = self._labels()[name]
        if search is not None:
            async for page in self.client.search_pages(search.kind, search.filters):
                yield page
            return
        session_factory, connector = self.sync.session_factory, self.sync.connector
        if session_factory is None or connector is None:
            raise RuntimeError("Connector runtime must be bound before syncing")

        def read() -> list[dict[str, Any]]:
            with session_factory() as session:
                return enriched_contact_rows(session, connector, self.account)

        rows = await asyncio.to_thread(read)
        if rows:
            yield rows

    def streams(self) -> list[Stream]:
        return [
            KeyedTableStream(self.sync, name, label, self._pages)
            for name, (label, _) in self._labels().items()
        ]

    async def preview_sync(
        self, *, session_factory: Any, connector: Any, streams: list[Stream]
    ) -> dict[str, Any]:
        self.sync.session_factory, self.sync.connector = session_factory, connector
        return await preview(self.connector_type, streams, self._pages)

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> list[str]:
        try:
            searches = parse_searches(config.get("searches"))
        except ValueError:
            return []
        return [f"ZoomInfo {search.label}" for search in searches] + [f"ZoomInfo {ENRICHED_LABEL}"]

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name=cls.api.display_name,
            documentation_url=cls.documentation_url,
            config_schema={
                "type": "object",
                "required": ["searches"],
                "properties": {
                    "searches": {
                        "type": "string",
                        "format": "textarea",
                        "title": "Saved searches",
                        "description": (
                            "One or more searches as JSON. Each has a name, a type (contact or "
                            "company), and filters using ZoomInfo's search field names. Each "
                            "sync runs them and lands the matches in tables. Searches cost no "
                            "credits and return no emails or phone numbers. Example: "
                            + SEARCH_EXAMPLE
                        ),
                    },
                    "max_enrich_per_run": {
                        "type": "integer",
                        "title": "Most contacts to enrich per run",
                        "default": DEFAULT_LIMIT,
                        "minimum": 1,
                        "maximum": MAX_LIMIT,
                        "description": (
                            "Enriching a contact spends one ZoomInfo credit. A write that "
                            "names more contacts than this is refused, and nothing is spent."
                        ),
                    },
                    "enrich_output_fields": {
                        "type": "array",
                        "title": "Fields to return when enriching",
                        "items": {"type": "string"},
                        "description": (
                            "ZoomInfo field names, such as email, phone, mobilePhone, and "
                            "jobTitle. Leave empty for id, name, email, phone, mobile phone, "
                            "job title, and company."
                        ),
                    },
                },
            },
            credentials_schema={
                "type": "object",
                "properties": {
                    "username": {
                        "type": "string",
                        "title": "Username",
                        "description": (
                            "The email address of the ZoomInfo user that has API access."
                        ),
                    },
                    "password": {
                        "type": "string",
                        "format": "password",
                        "title": "Password",
                        "description": (
                            "That user's ZoomInfo password. Leave empty if you use a key."
                        ),
                        SECRET_MARKER: True,
                    },
                    "client_id": {
                        "type": "string",
                        "title": "Client ID",
                        "description": (
                            "From Generate New Token in the ZoomInfo Admin Portal. Use this and "
                            "the private key instead of a password."
                        ),
                    },
                    "private_key": {
                        "type": "string",
                        "format": "password",
                        "title": "Private key",
                        "description": (
                            "The key shown once with the client ID. Paste all of it, including "
                            "the BEGIN and END lines."
                        ),
                        SECRET_MARKER: True,
                    },
                },
                "required": ["username"],
            },
            setup_guide=SetupGuide(
                console_url="https://app.zoominfo.com/admin",
                console_label="Open the ZoomInfo Admin Portal",
                steps=[
                    "Sign in to ZoomInfo as an administrator with the Open the ZoomInfo Admin "
                    "Portal link. API access is part of ZoomInfo's Enterprise API package, so if "
                    "the pages below are missing, ask your ZoomInfo account manager to turn it on.",
                    "Choose which sign-in to use. A password sign-in is simplest. First open "
                    "Admin Portal, then User Management, then Users, and select the user Lodge "
                    "should act as. Turn on API Access and select Save. Enter that user's email "
                    "as Username and their password as Password.",
                    "To use a key instead of a password, open Admin Portal, then Integrations, "
                    "then API & Webhooks, and select Generate New Token. ZoomInfo shows a Client "
                    "ID and a Private Key once. Copy both now. Enter the user's email as Username, "
                    "the Client ID, and the whole Private Key including its BEGIN and END lines. "
                    "Leave Password empty.",
                    "In Saved searches, describe what to find. Each search has a name, a type "
                    "(contact or company), and filters using ZoomInfo's own field names. "
                    "Example: " + SEARCH_EXAMPLE,
                    "Searches are free and return no emails or phone numbers. Each sync reruns "
                    "them and lands the matches as tables.",
                    "Set Most contacts to enrich per run. Getting a contact's email or phone is "
                    "a separate Enrich Contacts write that spends one ZoomInfo credit per "
                    "contact. It never runs during a sync. Lodge refuses any write that names "
                    "more contacts than this limit, and shows the credit cost before anyone "
                    "approves it.",
                    "Choose who can use the connection. It starts read-only. Tick Spend ZoomInfo "
                    "credits to enrich contacts only for people who should be able to propose "
                    "enrichment.",
                ],
            ),
        )


__all__ = ["ZoomInfoSource"]
