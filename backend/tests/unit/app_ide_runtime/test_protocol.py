from backend.app_ide_runtime.protocol import bootstrap_html, proxy_headers


def test_proxy_headers_strip_gateway_and_openvscode_credentials() -> None:
    headers = [
        (b"cookie", b"lodge_app_ide_session=outer; vscode-tkn=inner"),
    ]

    proxied = proxy_headers(headers)

    assert not any(name.lower() == b"cookie" for name, _value in proxied)


def test_bootstrap_opens_materialized_workspace_folder() -> None:
    html = bootstrap_html("00000000-0000-4000-8000-000000000123", "nonce")

    assert b"ide/?folder=%2Fworkspace" in html
