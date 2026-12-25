"""Return provider sign-in to the originating setup wizard without exposing tokens."""

import html
import json
from urllib.parse import urlsplit

from fastapi.responses import HTMLResponse


def completed_popup(account_id: str, frontend_url: str) -> HTMLResponse:
    parsed = urlsplit(frontend_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    message = json.dumps({"type": "lodge.connector.connected", "account_id": account_id})
    target = json.dumps(origin)
    return HTMLResponse(
        "<!doctype html><title>Account connected</title>"
        "<p>Account connected. Return to Lodge to choose what to connect.</p>"
        f'<p><a href="{html.escape(frontend_url)}">Return to Lodge</a></p>'
        f"<script>if(window.opener){{window.opener.postMessage({message},{target});window.close();}}</script>",
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
