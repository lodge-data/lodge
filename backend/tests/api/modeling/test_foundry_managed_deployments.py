import json

import httpx

from backend.config import settings


def _reset_managed_deployment_settings(monkeypatch) -> None:
    monkeypatch.setattr(settings, "managed_deployments_json", "")
    monkeypatch.setattr(settings, "managed_deployments_sentry_url", "")
    monkeypatch.setattr(settings, "managed_deployments_grafana_url", "")
    monkeypatch.setattr(settings, "managed_deployments_uptime_url", "")
    monkeypatch.setattr(settings, "managed_deployments_status_url", "")
    monkeypatch.setattr(settings, "frontend_url", "")


def _deployment_config(**overrides) -> str:
    payload = {
        "slug": "acme",
        "name": "Acme Ops",
        "base_url": "https://ops.example.com",
        "environment": "production",
        "region": "us-central",
        "plan": "pilot",
        **overrides,
    }
    return json.dumps([payload])


def test_managed_deployments_requires_admin(user_client, monkeypatch) -> None:
    _reset_managed_deployment_settings(monkeypatch)
    monkeypatch.setattr(settings, "internal_control_plane_enabled", True)

    response = user_client.get("/api/foundry/managed-deployments")

    assert response.status_code == 403


def test_managed_deployments_hidden_when_control_plane_disabled(admin_client, monkeypatch) -> None:
    _reset_managed_deployment_settings(monkeypatch)
    monkeypatch.setattr(settings, "internal_control_plane_enabled", False)

    response = admin_client.get("/api/foundry/managed-deployments")

    assert response.status_code == 404


def test_managed_deployments_reports_operational_deployment(
    admin_client,
    mock_httpx,
    monkeypatch,
) -> None:
    _reset_managed_deployment_settings(monkeypatch)
    monkeypatch.setattr(settings, "internal_control_plane_enabled", True)
    monkeypatch.setattr(settings, "managed_deployments_json", _deployment_config())
    monkeypatch.setattr(settings, "managed_deployments_grafana_url", "https://grafana.example.com")
    mock_httpx.get("https://ops.example.com/healthz/live").mock(
        return_value=httpx.Response(200, json={"status": "ok"})
    )
    mock_httpx.get("https://ops.example.com/healthz/ready").mock(
        return_value=httpx.Response(200, json={"status": "ready"})
    )
    mock_httpx.get("https://ops.example.com/api/status").mock(
        return_value=httpx.Response(200, json={"overall": "operational", "components": []})
    )
    mock_httpx.get("https://ops.example.com/login").mock(
        return_value=httpx.Response(200, text="<html>Lodge</html>")
    )

    response = admin_client.get("/api/foundry/managed-deployments")

    assert response.status_code == 200
    body = response.json()
    assert body["summary"] == {
        "total": 1,
        "operational": 1,
        "degraded": 0,
        "down": 0,
        "unknown": 0,
    }
    deployment = body["deployments"][0]
    assert deployment["slug"] == "acme"
    assert deployment["status"] == "operational"
    assert deployment["base_url"] == "https://ops.example.com"
    assert [check["state"] for check in deployment["checks"]] == ["ok", "ok", "ok", "ok"]
    assert body["links"]["grafana_url"] == "https://grafana.example.com"


def test_managed_deployments_marks_public_status_degraded(
    admin_client,
    mock_httpx,
    monkeypatch,
) -> None:
    _reset_managed_deployment_settings(monkeypatch)
    monkeypatch.setattr(settings, "internal_control_plane_enabled", True)
    monkeypatch.setattr(settings, "managed_deployments_json", _deployment_config())
    mock_httpx.get("https://ops.example.com/healthz/live").mock(return_value=httpx.Response(200))
    mock_httpx.get("https://ops.example.com/healthz/ready").mock(return_value=httpx.Response(200))
    mock_httpx.get("https://ops.example.com/api/status").mock(
        return_value=httpx.Response(200, json={"overall": "degraded"})
    )
    mock_httpx.get("https://ops.example.com/login").mock(return_value=httpx.Response(200))

    response = admin_client.get("/api/foundry/managed-deployments")

    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["degraded"] == 1
    assert body["deployments"][0]["status"] == "degraded"
    public_status = body["deployments"][0]["checks"][2]
    assert public_status["name"] == "public_status"
    assert public_status["state"] == "warn"
    assert public_status["detail"] == "overall=degraded"


def test_managed_deployments_surfaces_config_errors(admin_client, monkeypatch) -> None:
    _reset_managed_deployment_settings(monkeypatch)
    monkeypatch.setattr(settings, "internal_control_plane_enabled", True)
    monkeypatch.setattr(
        settings,
        "managed_deployments_json",
        json.dumps(
            [
                {"slug": "bad", "name": "Bad", "base_url": "javascript:alert(1)"},
                {
                    "slug": "bad-path",
                    "name": "Bad Path",
                    "base_url": "https://example.com",
                    "health_path": "//metadata.internal/health",
                },
            ]
        ),
    )

    response = admin_client.get("/api/foundry/managed-deployments")

    assert response.status_code == 200
    body = response.json()
    assert body["deployments"] == []
    assert body["summary"]["total"] == 0
    assert len(body["configuration_errors"]) == 2


def _mock_healthy_probes(mock_httpx) -> None:
    mock_httpx.get("https://ops.example.com/healthz/live").mock(
        return_value=httpx.Response(200, json={"status": "ok"})
    )
    mock_httpx.get("https://ops.example.com/healthz/ready").mock(
        return_value=httpx.Response(200, json={"status": "ready"})
    )
    mock_httpx.get("https://ops.example.com/api/status").mock(
        return_value=httpx.Response(200, json={"overall": "operational", "components": []})
    )
    mock_httpx.get("https://ops.example.com/login").mock(
        return_value=httpx.Response(200, text="<html>Lodge</html>")
    )


def test_fleet_api_key_fetches_build_info_and_is_never_echoed(
    admin_client, mock_httpx, monkeypatch
) -> None:
    _reset_managed_deployment_settings(monkeypatch)
    monkeypatch.setattr(settings, "internal_control_plane_enabled", True)
    monkeypatch.setattr(settings, "git_sha", "cafe1234deadbeef")
    monkeypatch.setattr(
        settings,
        "managed_deployments_json",
        _deployment_config(api_key="exk_monitor_sentinel"),
    )
    _mock_healthy_probes(mock_httpx)
    build_route = mock_httpx.get("https://ops.example.com/api/admin/build-info").mock(
        return_value=httpx.Response(
            200, json={"git_sha": "cafe1234deadbeef", "api_version": "1.8.0"}
        )
    )

    response = admin_client.get("/api/foundry/managed-deployments")

    assert response.status_code == 200
    body = response.json()
    deployment = body["deployments"][0]
    assert deployment["status"] == "operational"
    assert deployment["git_sha"] == "cafe1234deadbeef"
    assert deployment["api_version"] == "1.8.0"
    assert body["control_plane_git_sha"] == "cafe1234deadbeef"
    check_names = [check["name"] for check in deployment["checks"]]
    assert "build_info" in check_names
    # The monitor key was sent to the target...
    sent_auth = build_route.calls.last.request.headers["Authorization"]
    assert sent_auth == "Bearer exk_monitor_sentinel"
    # ...and never appears anywhere in the snapshot payload.
    assert "exk_monitor_sentinel" not in response.text


def test_fleet_build_info_failure_degrades_but_never_downs(
    admin_client, mock_httpx, monkeypatch
) -> None:
    _reset_managed_deployment_settings(monkeypatch)
    monkeypatch.setattr(settings, "internal_control_plane_enabled", True)
    monkeypatch.setattr(
        settings,
        "managed_deployments_json",
        _deployment_config(api_key="exk_monitor_sentinel"),
    )
    _mock_healthy_probes(mock_httpx)
    mock_httpx.get("https://ops.example.com/api/admin/build-info").mock(
        return_value=httpx.Response(401, json={"detail": "Invalid or revoked API key"})
    )

    response = admin_client.get("/api/foundry/managed-deployments")

    assert response.status_code == 200
    deployment = response.json()["deployments"][0]
    assert deployment["status"] == "degraded"
    assert deployment["git_sha"] is None
    build_check = next(c for c in deployment["checks"] if c["name"] == "build_info")
    assert build_check["state"] == "warn"
    assert "api key" in build_check["detail"]


def test_fleet_without_api_key_skips_build_info(admin_client, mock_httpx, monkeypatch) -> None:
    _reset_managed_deployment_settings(monkeypatch)
    monkeypatch.setattr(settings, "internal_control_plane_enabled", True)
    monkeypatch.setattr(settings, "managed_deployments_json", _deployment_config())
    _mock_healthy_probes(mock_httpx)

    response = admin_client.get("/api/foundry/managed-deployments")

    assert response.status_code == 200
    deployment = response.json()["deployments"][0]
    assert deployment["status"] == "operational"
    assert deployment["git_sha"] is None
    assert all(check["name"] != "build_info" for check in deployment["checks"])


def test_fleet_rejects_api_key_over_plain_http(admin_client, mock_httpx, monkeypatch) -> None:
    _reset_managed_deployment_settings(monkeypatch)
    monkeypatch.setattr(settings, "internal_control_plane_enabled", True)
    monkeypatch.setattr(
        settings,
        "managed_deployments_json",
        json.dumps(
            [
                {
                    "slug": "insecure",
                    "name": "Insecure",
                    "base_url": "http://customer.example.com",
                    "api_key": "exk_would_leak",
                }
            ]
        ),
    )

    response = admin_client.get("/api/foundry/managed-deployments")

    assert response.status_code == 200
    body = response.json()
    assert body["deployments"] == []
    assert any("https" in err for err in body["configuration_errors"])


def test_fleet_rejects_implausible_git_sha(admin_client, mock_httpx, monkeypatch) -> None:
    _reset_managed_deployment_settings(monkeypatch)
    monkeypatch.setattr(settings, "internal_control_plane_enabled", True)
    monkeypatch.setattr(
        settings,
        "managed_deployments_json",
        _deployment_config(api_key="exk_monitor_sentinel"),
    )
    _mock_healthy_probes(mock_httpx)
    mock_httpx.get("https://ops.example.com/api/admin/build-info").mock(
        return_value=httpx.Response(
            200, json={"git_sha": "<script>alert(1)</script>", "api_version": "1.8.0"}
        )
    )

    response = admin_client.get("/api/foundry/managed-deployments")

    assert response.status_code == 200
    deployment = response.json()["deployments"][0]
    assert deployment["git_sha"] is None
    build_check = next(c for c in deployment["checks"] if c["name"] == "build_info")
    assert build_check["state"] == "warn"
    assert "plausible" in build_check["detail"]
