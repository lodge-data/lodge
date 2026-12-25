from __future__ import annotations

import pytest

from backend.modules.managed_pipelines.agent_task_runtime import _is_local_http_url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://127.0.0.1:9980/health", True),
        ("http://localhost:9980/health", True),
        ("http://renderer.localhost:9980/health", True),
        ("http://[::1]:9980/health", True),
        ("file:///etc/passwd", False),
        ("gopher://127.0.0.1:9980/health", False),
        ("http://example.com/health", False),
        ("https://10.0.0.12/health", False),
    ],
)
def test_renderer_health_probe_url_must_be_local_http(url: str, expected: bool) -> None:
    assert _is_local_http_url(url) is expected
