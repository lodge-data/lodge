import json
from unittest.mock import Mock

import pytest
from lodge_egress import FetchResult

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.manufacturing_api import ManufacturingApiError
from backend.core.connectors.writers import get_writer
from backend.core.connectors.writers.connection import WriteConnection

CONFIG = {"hostname": "tenant.fa.example.oraclecloud.com"}
TOKEN = {"access_token": "test-token"}


@pytest.mark.asyncio
async def test_requisitions_page_by_header_id(monkeypatch):
    source = SourceRegistry.get("oracle_fusion")(TOKEN, CONFIG)
    page = Mock(
        side_effect=[
            {"items": [{"RequisitionHeaderId": 18, "Description": "α"}], "hasMore": True},
            {"items": [{"RequisitionHeaderId": 22}], "hasMore": False},
        ]
    )
    monkeypatch.setattr(source.api, "get", page)
    assert [row async for row in source.records("purchase requisitions")] == [
        {"RequisitionHeaderId": 18, "Description": "α"},
        {"RequisitionHeaderId": 22},
    ]
    assert page.call_args.args[0].endswith("&q=RequisitionHeaderId%3E18")


def test_bad_page_cannot_complete_sync(monkeypatch):
    source = SourceRegistry.get("oracle_fusion")(TOKEN, CONFIG)
    monkeypatch.setattr(source.api, "get", lambda _: {"items": [], "hasMore": True})
    with pytest.raises(ManufacturingApiError, match="without returning"):
        source._page(0, 1)


def test_create_requisition_header(monkeypatch, write_context, write_events):
    conn = Mock(return_value=WriteConnection(CONFIG, TOKEN, False))
    monkeypatch.setattr(
        "backend.core.connectors.providers.oracle_fusion_writeback.write_connection", conn
    )
    path = "/fscmRestApi/resources/11.13.18.05/purchaseRequisitions"
    confirmed = {"RequisitionHeaderId": 300100169321626, "Requisition": "10503655"}
    transport = Mock(return_value=FetchResult(201, path, {}, json.dumps(confirmed).encode()))
    monkeypatch.setattr("backend.core.connectors.writers.tenant_http.fetch", transport)
    writer = get_writer("oracle_fusion")
    record = {"RequisitioningBUId": "204", "PreparerId": "100010026864191"}
    assert (
        writer.write(
            write_context,
            record_type="RequisitionHeader",
            operation="create",
            record=record,
            request_id="1",
        )
        == confirmed
    )
    assert json.loads(transport.call_args.kwargs["body"]) == {
        "RequisitioningBUId": 204,
        "PreparerId": 100010026864191,
    }
    assert write_events == ["before_write"]
    assert transport.call_args.args == (f"https://{CONFIG['hostname']}{path}",)
    assert transport.call_args.kwargs["max_redirects"] == 0
    conn.assert_called_once_with(
        write_context, "oracle_fusion", "oracle_fusion.RequisitionHeader.create"
    )
