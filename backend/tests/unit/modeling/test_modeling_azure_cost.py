"""Tests for Azure-billed model-run cost attribution."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from backend.modules.modeling.azure_cost import AzureCostClient, AzureCostConfig, AzureCostDataError


class _Credential:
    def get_token(self, scope: str) -> SimpleNamespace:
        assert scope == "https://management.azure.com/.default"
        return SimpleNamespace(token="token")


def _client(handler: httpx.MockTransport) -> AzureCostClient:
    return AzureCostClient(
        AzureCostConfig("sub", "rg", "2025-03-01"),
        credential=_Credential(),
        transport=httpx.Client(transport=handler),
    )


def test_query_run_cost_filters_by_lodge_run_tag_and_preserves_microdollars() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = __import__("json").loads(request.content)
        assert body["dataset"]["filter"]["tags"] == {
            "name": "lodge_run_id",
            "operator": "In",
            "values": ["run-id"],
        }
        return httpx.Response(
            200,
            json={
                "properties": {
                    "columns": [
                        {"name": "PreTaxCost", "type": "Number"},
                        {"name": "Currency", "type": "String"},
                    ],
                    "rows": [["1.2345675", "USD"]],
                }
            },
        )

    cost = _client(httpx.MockTransport(handler)).query_run_cost(
        run_id="run-id",
        start=datetime(2026, 8, 25, tzinfo=timezone.utc),
        end=datetime(2026, 8, 26, tzinfo=timezone.utc),
    )

    assert cost == 1_234_568


def test_query_run_cost_returns_none_while_billing_data_is_absent() -> None:
    client = _client(httpx.MockTransport(lambda _request: httpx.Response(204)))

    assert client.query_run_cost(
        run_id="run-id",
        start=datetime(2026, 8, 25, tzinfo=timezone.utc),
        end=datetime(2026, 8, 26, tzinfo=timezone.utc),
    ) is None


def test_query_run_cost_rejects_non_usd_data_instead_of_mixing_currencies() -> None:
    client = _client(
        httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                json={
                    "properties": {
                        "columns": [{"name": "PreTaxCost"}, {"name": "Currency"}],
                        "rows": [[1, "EUR"]],
                    }
                },
            )
        )
    )

    with pytest.raises(AzureCostDataError, match="EUR"):
        client.query_run_cost(
            run_id="run-id",
            start=datetime(2026, 8, 25, tzinfo=timezone.utc),
            end=datetime(2026, 8, 26, tzinfo=timezone.utc),
        )
