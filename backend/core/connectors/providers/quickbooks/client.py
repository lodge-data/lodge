"""Company-scoped QuickBooks requests with durable rotating OAuth credentials."""

from __future__ import annotations

import logging
import re
import time
import uuid
from typing import Any, Callable

import httpx
from sqlmodel import Session, select

from backend.core.connectors.oauth.flow import refresh_access_token
from backend.core.connectors.oauth.providers import QUICKBOOKS_OAUTH
from backend.core.connectors.security.accounts import (
    load_connector_credentials,
    save_connector_credentials,
)
from backend.core.connectors.service_state import connection_in_service
from backend.models.connectors.configs import ConnectorConfig

ENTITIES = (
    "Account",
    "Vendor",
    "Customer",
    "Item",
    "Class",
    "Department",
    "TaxCode",
    "TaxRate",
    "Purchase",
    "Bill",
    "BillPayment",
    "Invoice",
    "Payment",
    "JournalEntry",
    "Deposit",
    "CreditMemo",
    "VendorCredit",
    "SalesReceipt",
    "RefundReceipt",
    "Transfer",
    "PurchaseOrder",
)
WRITE_ENTITIES = tuple(entity for entity in ENTITIES if entity not in {"TaxCode", "TaxRate"})

API_ORIGINS = {
    "production": "https://quickbooks.api.intuit.com",
    "sandbox": "https://sandbox-quickbooks.api.intuit.com",
}

logger = logging.getLogger(__name__)


class QuickBooksError(RuntimeError):
    """An accounting API failure with complete provider diagnostics."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        response: dict | None = None,
        intuit_tid: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response = response
        self.intuit_tid = intuit_tid
        self.retry_after = retry_after

    @property
    def codes(self) -> set[str]:
        fault = (self.response or {}).get("Fault")
        errors = fault.get("Error", []) if isinstance(fault, dict) else []
        return (
            {str(error.get("code")) for error in errors if isinstance(error, dict)}
            if isinstance(errors, list)
            else set()
        )

    def diagnostics(self) -> dict[str, Any]:
        return {
            "message": str(self),
            "status_code": self.status_code,
            "intuit_tid": self.intuit_tid,
            "response": self.response,
        }

    def failure_details(self) -> tuple[str, dict[str, Any]]:
        return "quickbooks_error", {"intuit_tid": self.intuit_tid, "status_code": self.status_code}


def company_identity(credentials: dict[str, Any]) -> tuple[str, str]:
    realm = credentials.get("realm_id")
    environment = credentials.get("environment", "production")
    if not isinstance(realm, str) or not re.fullmatch(r"[0-9]{1,32}", realm):
        raise QuickBooksError("Connect a QuickBooks company before syncing or writing records.")
    if environment not in API_ORIGINS:
        raise QuickBooksError("QuickBooks environment must be production or sandbox.")
    return realm, environment


class QuickBooksClient:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        connector_id: uuid.UUID,
        project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        before_write: Callable[[], None] | None = None,
        actor_id: uuid.UUID | str | None = None,
        background: bool = False,
    ) -> None:
        self.session_factory = session_factory
        self.connector_id = connector_id
        self.project_id = project_id
        self.tenant_id = tenant_id
        self.before_write = before_write
        self.actor_id = actor_id
        self.background = background
        self.company_url: str | None = None
        self.last_intuit_tid: str | None = None
        self.last_status_code: int | None = None

    def _authorization(self, action: str = "read") -> tuple[str, str]:
        # Refresh and persist under the same lock: source and destination may
        # use this connection concurrently, and Intuit rotates refresh tokens.
        with self.session_factory() as session:
            connector = session.exec(
                select(ConnectorConfig)
                .where(
                    ConnectorConfig.id == self.connector_id,
                    ConnectorConfig.project_id == self.project_id,
                    ConnectorConfig.tenant_id == self.tenant_id,
                )
                .with_for_update()
            ).first()
            if (
                connector is None
                or connector.connector_type != "quickbooks"
                or not connection_in_service(connector.status, connector.last_error_kind)
            ):
                raise QuickBooksError("QuickBooks connection is unavailable in this project.")
            if connector.account_id is not None:
                from backend.models.connectors.accounts import ConnectorAccount

                session.exec(
                    select(ConnectorAccount)
                    .where(
                        ConnectorAccount.id == connector.account_id,
                    )
                    .with_for_update()
                ).one()
            credentials = load_connector_credentials(
                session,
                connector,
                actor_id=self.actor_id,
                action=action,
                background=self.background,
            )
            realm, environment = company_identity(credentials)
            token = credentials.get("access_token")
            if not token or float(credentials.get("expires_at") or 0) <= time.time() + 60:
                refresh_token = credentials.get("refresh_token")
                if not isinstance(refresh_token, str) or not refresh_token:
                    raise QuickBooksError("Reconnect QuickBooks: the refresh token is missing.")
                response = refresh_access_token(
                    QUICKBOOKS_OAUTH,
                    refresh_token,
                    tenant_id=credentials.get("oauth_client_tenant_id"),
                )
                token = response.get("access_token")
                rotated = response.get("refresh_token")
                if (
                    not isinstance(token, str)
                    or not token
                    or not isinstance(rotated, str)
                    or not rotated
                ):
                    raise QuickBooksError(
                        "QuickBooks token refresh returned incomplete credentials."
                    )
                credentials.update(
                    access_token=token,
                    refresh_token=rotated,
                    expires_at=time.time() + float(response.get("expires_in") or 0),
                )
                credentials.pop("__lodge_actor_id", None)
                credentials.pop("__lodge_background", None)
                save_connector_credentials(session, connector, credentials)
                session.commit()
            company_url = f"{API_ORIGINS[environment]}/v3/company/{realm}"
            if self.company_url is not None and self.company_url != company_url:
                raise QuickBooksError("The connected company changed; review this request again.")
            self.company_url = company_url
            return company_url, str(token)

    def request(
        self, method: str, path: str, *, params: dict | None = None, body: dict | None = None
    ) -> dict:
        action = "read"
        if method == "POST":
            entity = next((value for value in WRITE_ENTITIES if value.lower() == path), None)
            if entity is None:
                raise QuickBooksError("Unsupported QuickBooks write endpoint.")
            action = f"quickbooks.{entity}.{'update' if body and body.get('Id') else 'create'}"
        base, token = self._authorization(action)
        if method == "POST" and self.before_write is not None:
            self.before_write()
        try:
            with httpx.Client(timeout=30.0, follow_redirects=False) as client:
                response = client.request(
                    method,
                    f"{base}/{path}",
                    params=params,
                    json=body,
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                )
        except httpx.RequestError as exc:
            raise QuickBooksError(
                "QuickBooks request did not complete; retry with the same request ID."
            ) from exc
        from backend.core.connectors.sources.errors import parse_retry_after

        intuit_tid = response.headers.get("intuit_tid")
        self.last_intuit_tid = intuit_tid
        self.last_status_code = response.status_code
        retry_after = parse_retry_after(response.headers)
        logger.info(
            "QuickBooks response connector=%s project=%s tenant=%s "
            "method=%s path=%s status=%s intuit_tid=%s",
            self.connector_id,
            self.project_id,
            self.tenant_id,
            method,
            path,
            response.status_code,
            intuit_tid,
        )
        if response.status_code == 401:
            from types import SimpleNamespace

            from backend.core.connectors.security.step_tokens import record_rejected_token

            record_rejected_token(
                SimpleNamespace(
                    id=self.connector_id, project_id=self.project_id, tenant_id=self.tenant_id
                ),
                token,
                session_factory=self.session_factory,
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise QuickBooksError(
                "QuickBooks returned an invalid JSON response.",
                status_code=response.status_code,
                response={"body": response.text},
                intuit_tid=intuit_tid,
                retry_after=retry_after,
            ) from exc
        if response.status_code >= 300 or not isinstance(data, dict) or data.get("Fault"):
            fault = data.get("Fault", {}) if isinstance(data, dict) else {}
            errors = fault.get("Error", []) if isinstance(fault, dict) else []
            details = (
                "; ".join(
                    ": ".join(
                        str(error[field])
                        for field in ("code", "Message", "Detail")
                        if error.get(field)
                    )
                    for error in errors
                    if isinstance(error, dict)
                )
                if isinstance(errors, list)
                else ""
            )
            message = f"QuickBooks rejected the request (HTTP {response.status_code})."
            codes = (
                {str(error.get("code")) for error in errors if isinstance(error, dict)}
                if isinstance(errors, list)
                else set()
            )
            if codes.intersection({"5020", "5030", "6190"}):
                message += (
                    " This company cannot use the requested feature. Review its QuickBooks "
                    "subscription, permissions, and selected record types, then retry. "
                    "Existing Lodge records are preserved."
                )
            if intuit_tid:
                message += f" Support reference: {intuit_tid}."
            raise QuickBooksError(
                message + (" " + details if details else ""),
                status_code=response.status_code,
                response=data if isinstance(data, dict) else {"body": data},
                intuit_tid=intuit_tid,
                retry_after=retry_after,
            )
        return data

    def query_page(self, entity: str, position: int = 1) -> list[dict[str, Any]]:
        if entity not in ENTITIES or position < 1:
            raise QuickBooksError("Unsupported QuickBooks record type or page position.")
        active_filter = (
            " WHERE Active IN (true, false)"
            if entity
            in {
                "Account",
                "Vendor",
                "Customer",
                "Item",
                "Class",
                "Department",
                "TaxCode",
                "TaxRate",
            }
            else ""
        )
        data = self.request(
            "GET",
            "query",
            params={
                "query": (
                    f"SELECT * FROM {entity}{active_filter} "
                    f"STARTPOSITION {position} MAXRESULTS 1000"
                ),
            },
        )
        response = data.get("QueryResponse")
        if not isinstance(response, dict):
            raise QuickBooksError(
                "QuickBooks query response is missing.",
                response=data,
                status_code=self.last_status_code,
                intuit_tid=self.last_intuit_tid,
            )
        records = response.get(entity, [])
        if not isinstance(records, list) or any(
            not isinstance(row, dict) or not row.get("Id") for row in records
        ):
            raise QuickBooksError(
                "QuickBooks returned malformed records.",
                response=data,
                status_code=self.last_status_code,
                intuit_tid=self.last_intuit_tid,
            )
        return records

    @staticmethod
    def validate_write(entity: str, operation: str, payload: dict) -> None:
        if entity not in WRITE_ENTITIES or operation not in {"create", "update"}:
            raise QuickBooksError("Choose a supported QuickBooks record type and create or update.")
        if not isinstance(payload, dict) or not payload:
            raise QuickBooksError("QuickBooks writeback requires a nonempty record.")
        if operation == "create" and ("Id" in payload or "SyncToken" in payload):
            raise QuickBooksError("Create must not include an existing record ID or SyncToken.")
        if operation == "update" and (
            not payload.get("Id") or payload.get("SyncToken") in (None, "")
        ):
            raise QuickBooksError("Update requires the record ID and reviewed SyncToken.")

    def write(self, entity: str, operation: str, payload: dict, request_id: str) -> dict:
        self.validate_write(entity, operation, payload)
        if not re.fullmatch(r"[a-zA-Z0-9-]{1,50}", request_id):
            raise QuickBooksError("A stable QuickBooks request ID is required.")
        data = self.request("POST", entity.lower(), params={"requestid": request_id}, body=payload)
        result = data.get(entity)
        if not isinstance(result, dict) or not result.get("Id"):
            raise QuickBooksError(
                "QuickBooks did not confirm the written record ID.",
                response=data,
                status_code=self.last_status_code,
                intuit_tid=self.last_intuit_tid,
            )
        return result
