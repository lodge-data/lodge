"""Azure Cost Management reconciliation for tagged model-job charges."""

from __future__ import annotations

import functools
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from urllib.parse import quote

import httpx

from backend.core.connectors.sources.errors import parse_retry_after
from backend.modules.modeling.azure_ml import AzureMLRequestError


class AzureCostDataError(RuntimeError):
    """Azure returned cost data that cannot be safely attributed in USD."""


@dataclass(frozen=True)
class AzureCostConfig:
    subscription_id: str
    resource_group: str
    api_version: str


class AzureCostClient:
    def __init__(
        self,
        config: AzureCostConfig,
        *,
        credential: Any | None = None,
        transport: httpx.Client | None = None,
    ) -> None:
        if credential is None:
            from azure.identity import DefaultAzureCredential

            credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
        self._config = config
        self._credential = credential
        self._transport = transport or httpx.Client(timeout=30.0)

    def _url(self) -> str:
        cfg = self._config
        return (
            "https://management.azure.com/subscriptions/"
            f"{quote(cfg.subscription_id, safe='')}/resourceGroups/"
            f"{quote(cfg.resource_group, safe='')}/providers/"
            "Microsoft.CostManagement/query"
            f"?api-version={quote(cfg.api_version, safe='')}"
        )

    def _headers(self) -> dict[str, str]:
        token = self._credential.get_token("https://management.azure.com/.default")
        return {"Authorization": f"Bearer {token.token}", "Content-Type": "application/json"}

    def query_run_cost(
        self,
        *,
        run_id: str,
        start: datetime,
        end: datetime,
    ) -> int | None:
        """Return negotiated PreTaxCost in micro-USD, or None while no tagged data exists."""

        return self.query_tagged_cost(
            tag_name="lodge_run_id",
            tag_value=run_id,
            start=start,
            end=end,
            operation="query tagged run cost",
        )

    def query_tagged_cost(
        self,
        *,
        tag_name: str,
        tag_value: str,
        start: datetime,
        end: datetime,
        operation: str = "query tagged cost",
    ) -> int | None:
        """Return negotiated PreTaxCost for one exact resource tag."""

        body = {
            "type": "Usage",
            "timeframe": "Custom",
            "timePeriod": {
                "from": start.astimezone(timezone.utc).isoformat(),
                "to": end.astimezone(timezone.utc).isoformat(),
            },
            "dataset": {
                "granularity": "None",
                "aggregation": {
                    "totalCost": {"name": "PreTaxCost", "function": "Sum"},
                },
                "filter": {
                    "tags": {
                        "name": tag_name,
                        "operator": "In",
                        "values": [tag_value],
                    }
                },
            },
        }
        response = self._transport.post(self._url(), headers=self._headers(), json=body)
        if response.status_code == 204:
            return None
        if response.status_code >= 400:
            try:
                payload = response.json()
                detail = str(payload.get("error", payload))
            except ValueError:
                detail = response.text
            raise AzureMLRequestError(
                operation,
                response.status_code,
                detail,
                retry_after_seconds=parse_retry_after(response.headers),
            )
        payload = response.json()
        properties = payload.get("properties") if isinstance(payload, dict) else None
        if not isinstance(properties, dict):
            raise AzureCostDataError("Azure Cost response has no properties object")
        columns = properties.get("columns")
        rows = properties.get("rows")
        if not isinstance(columns, list) or not isinstance(rows, list):
            raise AzureCostDataError("Azure Cost response has invalid columns or rows")
        if not rows:
            return None
        names = [column.get("name") if isinstance(column, dict) else None for column in columns]
        try:
            cost_index = names.index("PreTaxCost")
            currency_index = names.index("Currency")
        except ValueError as exc:
            raise AzureCostDataError("Azure Cost response omits PreTaxCost or Currency") from exc
        total = Decimal("0")
        for row in rows:
            if not isinstance(row, list) or len(row) <= max(cost_index, currency_index):
                raise AzureCostDataError("Azure Cost response contains a malformed row")
            if row[currency_index] != "USD":
                raise AzureCostDataError(
                    f"Azure returned unsupported cost currency {row[currency_index]!r}"
                )
            total += Decimal(str(row[cost_index]))
        return int((total * Decimal(1_000_000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@functools.cache
def shared_cost_client(
    subscription_id: str, resource_group: str, api_version: str
) -> AzureCostClient:
    """One client per process and scope, so the HTTP pool and Azure token cache are reused.

    ``httpx.Client`` and ``DefaultAzureCredential`` are both safe to share across
    worker threads.
    """

    return AzureCostClient(
        AzureCostConfig(
            subscription_id=subscription_id,
            resource_group=resource_group,
            api_version=api_version,
        )
    )
