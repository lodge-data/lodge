"""Return provider sign-in to the originating setup wizard without exposing tokens."""

import html
import json
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import HTMLResponse

_STYLE = (
    ":root{color-scheme:light dark}"
    "body{margin:0;min-height:100vh;display:grid;place-items:center;"
    "font:15px/1.5 system-ui,sans-serif}"
    "main{max-width:26rem;padding:2rem}"
    "h1{font-size:1.25rem;margin:0 0 .5rem}p{margin:0 0 1rem}a{color:inherit}"
)


def sign_in_page(
    heading: str,
    text: str,
    frontend_url: str,
    *,
    status_code: int = 200,
    script: str = "",
) -> HTMLResponse:
    """A short page in the provider's sign-in window."""
    title = html.escape(heading)
    return HTMLResponse(
        "<!doctype html><meta name=viewport content='width=device-width'>"
        f"<title>{title}</title><style>{_STYLE}</style>"
        f"<main><h1>{title}</h1><p>{html.escape(text)}</p>"
        f'<p><a href="{html.escape(frontend_url)}">Return to Lodge</a></p></main>{script}',
        status_code=status_code,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def _tell_opener(message: dict[str, str], frontend_url: str) -> str:
    parsed = urlsplit(frontend_url)
    message_json = html.escape(json.dumps(message))
    target = html.escape(f"{parsed.scheme}://{parsed.netloc}")
    # A file, because the site's security policy refuses inline scripts.
    return (
        f'<script src="/connector-sign-in.js" data-message="{message_json}" '
        f'data-target="{target}"></script>'
    )


def completed_popup(account_id: str, frontend_url: str) -> HTMLResponse:
    return sign_in_page(
        "Account connected",
        "Return to Lodge to choose what to connect.",
        frontend_url,
        script=_tell_opener(
            {"type": "lodge.connector.connected", "account_id": account_id}, frontend_url
        ),
    )


def failed_sign_in(
    request: Request, heading: str, text: str, frontend_url: str, *, status_code: int = 400
) -> HTMLResponse:
    """Say why the sign-in stopped, here and in the setup wizard that opened it."""
    from backend.api.connectors.oauth_session import S_ACCOUNT_ID, S_SETUP_ONLY

    script = ""
    if request.session.get(S_SETUP_ONLY) is True:
        message = {
            "type": "lodge.connector.failed",
            "account_id": str(request.session.get(S_ACCOUNT_ID) or ""),
            "message": f"{heading}. {text}",
        }
        script = _tell_opener(message, frontend_url)
    return sign_in_page(heading, text, frontend_url, status_code=status_code, script=script)
