from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

from backend.modules.ontology.timeseries import summary_cache_storage


def test_summary_cache_reuses_connection_pool_across_threads(monkeypatch):
    client = object()
    connect = Mock(return_value=client)
    monkeypatch.setattr(summary_cache_storage.redis.Redis, "from_url", connect)
    summary_cache_storage.cache_client.cache_clear()
    try:
        assert summary_cache_storage.cache_client() is client
        with ThreadPoolExecutor(max_workers=8) as executor:
            clients = executor.map(lambda _: summary_cache_storage.cache_client(), range(32))
            assert all(value is client for value in clients)
        connect.assert_called_once_with(
            summary_cache_storage.settings.redis_url,
            decode_responses=False,
            socket_connect_timeout=0.2,
            socket_timeout=0.5,
        )
    finally:
        summary_cache_storage.cache_client.cache_clear()
