import json
from unittest.mock import Mock

import pytest
from lodge_egress import FetchResult

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.writers import get_writer
from backend.core.connectors.writers.connection import WriteConnection

CONFIG = {"account": "1234_SB1"}
TOKEN = {"access_token": "unit-test"}
BASE = "https://1234-sb1.suitetalk.api.netsuite.com/services/rest/record/v1/purchaseOrder"


@pytest.mark.asyncio
async def test_reads_order_details(monkeypatch):
    source = SourceRegistry.get("netsuite")(TOKEN, CONFIG)
    order = {"id": "4", "memo": "test", "item": {"items": [{"rate": 12}]}}
    get = Mock(side_effect=[{"items": [{"id": "4"}], "offset": 0, "hasMore": False}, order])
    monkeypatch.setattr(source.api, "get", get)
    assert [row async for row in source.records("purchase orders")] == [order]
    assert get.call_args.args == (BASE + "/4?expandSubResources=true",)


@pytest.mark.parametrize("operation", ["create", "update"])
def test_order_delivery(monkeypatch, write_context, write_events, operation):
    conn = Mock(return_value=WriteConnection(CONFIG, TOKEN, False))
    monkeypatch.setattr(
        "backend.core.connectors.providers.netsuite_writeback.write_connection", conn
    )
    url = BASE if operation == "create" else BASE + "/45"
    transport = Mock(return_value=FetchResult(204, url, {"Location": BASE + "/45"}, b""))
    monkeypatch.setattr("backend.core.connectors.writers.tenant_http.fetch", transport)
    body = (
        {"entity": {"id": "13"}, "item": {"items": [{"item": {"id": "8"}, "rate": 10}]}}
        if operation == "create"
        else {"memo": "Updated"}
    )
    record = {"order": body} if operation == "create" else {"id": "45", **body}
    writer = get_writer("netsuite")
    writer.validate("PurchaseOrder", operation, record)
    assert writer.write(
        write_context,
        record_type="PurchaseOrder",
        operation=operation,
        record=record,
        request_id="r",
    ) == {"id": "45"}
    assert write_events == ["before_write"]
    assert transport.call_args.args == (url,)
    assert json.loads(transport.call_args.kwargs["body"]) == body
    conn.assert_called_once_with(write_context, "netsuite", f"netsuite.PurchaseOrder.{operation}")
