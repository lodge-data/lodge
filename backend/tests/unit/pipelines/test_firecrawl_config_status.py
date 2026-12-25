import httpx
import pytest

from backend.api.platform.firecrawl import _probe_firecrawl

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_probe_firecrawl_running(respx_mock):
    respx_mock.get("http://firecrawl.local/").mock(
        return_value=httpx.Response(200, json={"message": "Firecrawl API"})
    )

    status, message = await _probe_firecrawl("http://firecrawl.local")

    assert status == "running"
    assert message is None


@pytest.mark.asyncio
async def test_probe_firecrawl_unreachable_on_server_error(respx_mock):
    respx_mock.get("http://firecrawl.local/").mock(return_value=httpx.Response(503))

    status, message = await _probe_firecrawl("http://firecrawl.local")

    assert status == "unreachable"
    assert message == "Firecrawl returned HTTP 503"


@pytest.mark.asyncio
async def test_probe_firecrawl_unreachable_on_network_error(respx_mock):
    respx_mock.get("http://firecrawl.local/").mock(
        side_effect=httpx.ConnectError("connection refused")
    )

    status, message = await _probe_firecrawl("http://firecrawl.local")

    assert status == "unreachable"
    assert message is not None
    assert "connection refused" in message
