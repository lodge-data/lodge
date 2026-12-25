"""ERPNext documents and their line items from one site's REST API."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any
from urllib.parse import quote, unquote, urlencode, urlsplit

from backend.core.connectors.sources.manufacturing_api import (
    ManufacturingApiError,
    ManufacturingTableSource,
    ReadOnlyApi,
    https_endpoint,
    required_text,
    validate_row,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec, SetupGuide

PAGE_SIZE = 500
#: Enough for a preview, so previewing does not download a full page of every type.
FIRST_PAGE_SIZE = 20
RESOURCE_PATH = "/api/resource"
#: Separates a document type from the line items read out of it.
LINES_OF = " > "
#: ERPNext's own rule for record type names. A slash would reach a different ERPNext route.
_DOCTYPE = re.compile(r"[^\W_][\w -]{0,139}")
DEFAULT_RECORD_TYPES = [
    "Item",
    "Bin",
    "Customer",
    "Supplier",
    "Sales Order",
    "Sales Order > Sales Order Item",
    "Purchase Order",
    "Purchase Order > Purchase Order Item",
    "Work Order",
]


def resource_url(config: dict[str, Any]) -> str:
    """The site's REST root; ERPNext always serves it from the top of the site."""
    site = https_endpoint(required_text(config, "site_url").strip())
    if urlsplit(site).path:
        raise ValueError(
            "Enter only the site address, such as https://yourcompany.erpnext.com, "
            "without anything after it."
        )
    return site + RESOURCE_PATH


def split_record_type(value: Any) -> tuple[str, ...]:
    """``"Sales Order > Sales Order Item"`` as its document type, then its line type."""
    names = (
        tuple(name.strip() for name in value.split(LINES_OF.strip()))
        if isinstance(value, str)
        else ()
    )
    if len(names) not in (1, 2) or any(not _DOCTYPE.fullmatch(name) for name in names):
        raise ValueError(
            f"{value!r} is not a record type. Use the ERPNext name, such as Purchase Order, or "
            "Purchase Order > Purchase Order Item for the lines inside each order."
        )
    return names


def record_types(config: dict[str, Any]) -> list[str]:
    chosen = config.get("record_types", DEFAULT_RECORD_TYPES)
    if not isinstance(chosen, list) or not chosen:
        raise ValueError("Choose at least one ERPNext record type to read.")
    names = [LINES_OF.join(split_record_type(value)) for value in chosen]
    if len(set(names)) != len(names):
        raise ValueError("Each ERPNext record type can be listed only once.")
    return names


def doctype_path(*names: str) -> str:
    return "/".join(quote(name, safe="") for name in names)


def record_type_of(source_path: str) -> tuple[str, ...] | None:
    """The record type a synced table holds, from the path its sync stored."""
    parts = urlsplit(source_path)
    if parts.scheme != "https" or not parts.path.startswith(RESOURCE_PATH + "/"):
        return None
    names = [unquote(name) for name in parts.path[len(RESOURCE_PATH) + 1 :].split("/")]
    try:
        return split_record_type(LINES_OF.join(names))
    except ValueError:
        return None


def auth_headers(credentials: dict[str, Any]) -> dict[str, str]:
    key, secret = (required_text(credentials, name).strip() for name in ("api_key", "api_secret"))
    return {"Authorization": f"token {key}:{secret}"}


@SourceRegistry.register
class ERPNextSource(ManufacturingTableSource):
    connector_type = "erpnext"
    SCOPE_FIELDS = ["site_url", "record_types"]

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]):
        super().__init__(credentials, config)
        self.api = ReadOnlyApi(resource_url(config), auth_headers(credentials), subtree=True)
        self.stream_names = record_types(config)

    def keys(self, name: str) -> list[str]:
        return ["name"]

    def source_path(self, name: str) -> str:
        return f"{self.api.endpoint}/{doctype_path(*split_record_type(name))}"

    def _page(self, name: str, after: str | int | None, limit: int) -> list[dict[str, Any]]:
        names = split_record_type(name)
        parent, doctype = names[0], names[-1]
        filters: list[list[Any]] = []
        query: dict[str, Any] = {
            "fields": '["*"]',
            "order_by": "name asc",
            "limit_page_length": limit,
        }
        if len(names) == 2:
            filters.append([doctype, "parenttype", "=", parent])
            # ERPNext decides who may read a line from the document it belongs to.
            query["parent"] = parent
        if after is not None:
            filters.append([doctype, "name", ">", after])
        query["filters"] = json.dumps(filters)
        url = f"{self.api.endpoint}/{doctype_path(doctype)}?{urlencode(query, quote_via=quote)}"
        try:
            payload = self.api.get(url)
        except ManufacturingApiError as exc:
            raise ManufacturingApiError(
                _explain(exc, name), status=exc.status, retry_after=exc.retry_after
            ) from None
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise ManufacturingApiError("ERPNext did not return a list of records.")
        for row in rows:
            validate_row(row, ["name"])
        return rows

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            for name in self.stream_names:
                self._page(name, None, 1)
        except ManufacturingApiError as exc:
            return False, str(exc)
        return True, None

    async def records(self, name: str):
        after: str | int | None = None
        # Reading on from the last name, not from a row number, means a record added
        # during the sync cannot push another one off the page. A site may cap the
        # page size, so only an empty page is the end.
        while rows := await asyncio.to_thread(
            self._page, name, after, FIRST_PAGE_SIZE if after is None else PAGE_SIZE
        ):
            names = {row["name"] for row in rows}
            if len(names) != len(rows) or after in names:
                raise ManufacturingApiError(
                    f"ERPNext repeated a {name} record; the sync is incomplete."
                )
            for row in rows:
                yield row
            after = rows[-1]["name"]

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> list[str]:
        return [f"ERPNext {name}" for name in record_types(config)]

    @classmethod
    def spec(cls) -> ConfigSpec:
        secret = {"type": "string", "format": "password", SECRET_MARKER: True}
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="ERPNext",
            documentation_url="https://docs.frappe.io/framework/user/en/api/rest",
            config_schema={
                "type": "object",
                "required": ["site_url"],
                "properties": {
                    "site_url": {
                        "type": "string",
                        "format": "uri",
                        "title": "Site address",
                        "description": (
                            "The address you open ERPNext at, such as "
                            "https://yourcompany.erpnext.com. It must be reachable from the "
                            "internet over HTTPS."
                        ),
                    },
                    "record_types": {
                        "type": "array",
                        "items": {"type": "string"},
                        "default": DEFAULT_RECORD_TYPES,
                        "title": "Record types",
                        "description": (
                            "ERPNext names of what to read, including your own custom types. "
                            "Each becomes a table. For the lines inside a document, write both "
                            "names: Purchase Order > Purchase Order Item. Lodge can only change "
                            "records of the types listed here."
                        ),
                    },
                },
            },
            credentials_schema={
                "type": "object",
                "required": ["api_key", "api_secret"],
                "properties": {
                    "api_key": {
                        **secret,
                        "title": "API key",
                        "description": "Shown on the ERPNext user under API Access.",
                    },
                    "api_secret": {
                        **secret,
                        "title": "API secret",
                        "description": "Shown once, when you generate the keys.",
                    },
                },
            },
            setup_guide=SetupGuide(
                console_url="https://docs.frappe.io/framework/user/en/guides/integration/rest_api/token_based_authentication",
                console_label="Open the ERPNext key guide",
                steps=[
                    "In ERPNext, open the User list and create a user for Lodge. Give it only "
                    "the roles for the records Lodge should read or change.",
                    "Open that user, go to Settings, then API Access, and choose Generate Keys.",
                    "Copy the API secret from the window that opens. ERPNext shows it once.",
                    "Paste the API key and API secret here, and enter your site address.",
                    "Choose the record types to read. Lodge changes nothing in ERPNext until "
                    "you allow it on this connection.",
                ],
            ),
            features={
                "supports_incremental": False,
                "trigger_modes": ["manual", "scheduled"],
                "default_sync_interval_minutes": 60,
                "minimum_sync_interval_minutes": 5,
            },
        )


def _explain(exc: ManufacturingApiError, name: str) -> str:
    if exc.status == 401:
        return "ERPNext did not accept the API key and secret. Generate new keys and reconnect."
    if exc.status == 403:
        # ERPNext gives this answer for a name it does not know, too.
        return (
            f"The ERPNext user cannot read {name}. Check the spelling, and give the user a "
            "role that can read it."
        )
    if exc.status == 404:
        return f"ERPNext has no record type called {name}. Check the spelling."
    return f"Could not read {name} from ERPNext: {exc}"
