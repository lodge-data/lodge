"""The small server-rendered pages of email signup.

Choose a password, or a page saying a link no longer works.

They are self-contained (inline style, no script) and served with a strict
Content Security Policy, so the page that receives a password trusts nothing
but itself.
"""

from __future__ import annotations

import html
from urllib.parse import urlencode

from fastapi.responses import HTMLResponse

from backend.config import settings
from backend.core.auth.password_setup import MIN_PASSWORD_LENGTH


def page(title: str, body: str, *, status_code: int = 200) -> HTMLResponse:
    """A page in the signup style. ``body`` is trusted HTML."""
    document = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{html.escape(title)}</title>
<style>{_PAGE_STYLE}</style></head>
<body><main><p class="brand">Lodge</p>{body}</main></body></html>"""
    return HTMLResponse(
        document,
        status_code=status_code,
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; "
                "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
            ),
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        },
    )


def choose_password_page(
    *,
    token: str,
    email: str,
    needs_name: bool,
    idea: str,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """Choose a password (and a name, when signup did not ask) to open the workspace."""
    action = html.escape(f"/api/self-serve/verify?{urlencode({'token': token})}", quote=True)
    error_html = f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    name_field = (
        '<label for="display_name">Your name</label>'
        '<input id="display_name" name="display_name" type="text" autocomplete="name" '
        'maxlength="256" required>'
        if needs_name
        else ""
    )
    # The idea becomes the first chat message, so the person sees it before
    # anything runs. Someone else could have typed this address on the form.
    idea_html = (
        "<p>Your first chat will start with this message:</p>"
        f"<blockquote>{html.escape(idea)}</blockquote>"
        if idea
        else ""
    )
    body = (
        "<h1>Choose a password</h1>"
        f"<p>You will sign in to Lodge as {html.escape(email)}.</p>"
        f"{idea_html}{error_html}"
        f'<form method="post" action="{action}">'
        f"{name_field}"
        '<label for="password">Password</label>'
        '<input id="password" name="password" type="password" autocomplete="new-password" '
        f'minlength="{MIN_PASSWORD_LENGTH}" required>'
        f"<small>At least {MIN_PASSWORD_LENGTH} characters with mixed character types.</small>"
        '<button type="submit">Open my workspace</button></form>'
    )
    return page("Choose a password for Lodge", body, status_code=status_code)


def link_problem_page(message: str, *, status_code: int = 400) -> HTMLResponse:
    signup = html.escape(settings.self_serve_signup_public_url, quote=True)
    return page(
        "This link does not work",
        "<h1>This link does not work.</h1>"
        f"<p>{html.escape(message)}</p>"
        f'<p><a href="{signup}">Sign up again</a> or <a href="/login">sign in</a>.</p>',
        status_code=status_code,
    )


def unavailable_page() -> HTMLResponse:
    return page(
        "Signup is unavailable",
        "<h1>Signup is unavailable right now.</h1>"
        "<p>Your link still works. Try it again in a few minutes.</p>",
        status_code=503,
    )


# The landing page's tokens (paper, ink, hairline) so these pages match lodgelabs.ai.
_PAGE_STYLE = " ".join(
    [
        "body{margin:0;background:#0e0d0c;color:#ece9e4;",
        "font:16px/1.5 system-ui,-apple-system,sans-serif}",
        "main{max-width:520px;margin:12vh auto;padding:40px;",
        "border:1px solid rgba(236,233,228,.24);background:#181614}",
        "@media (max-width:600px){main{margin:16px;padding:24px}}",
        "p.brand{font:600 12px/1 ui-monospace,SFMono-Regular,Menlo,monospace;",
        "letter-spacing:.06em;text-transform:uppercase;color:#ece9e4}",
        "h1{font-size:36px;font-weight:500;letter-spacing:-.03em;line-height:1.05;margin:0 0 20px}",
        "p,small{color:#a29c94;line-height:1.6}",
        "blockquote{margin:0 0 16px;padding:12px 16px;border-left:2px solid #ece9e4;",
        "white-space:pre-wrap;overflow-wrap:anywhere;color:#ece9e4}",
        "form{display:flex;flex-direction:column;gap:8px;margin-top:20px}",
        "label{font-size:14px;color:#ece9e4}",
        "input{padding:12px;border:1px solid rgba(236,233,228,.32);background:#0e0d0c;",
        "color:#ece9e4;font:inherit}",
        "input:focus-visible{outline:1px solid #ece9e4;outline-offset:2px}",
        "button{margin-top:16px;padding:15px 20px;border:1px solid #ece9e4;",
        "background:#ece9e4;color:#0e0d0c;",
        "font:600 12px/1 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.06em;",
        "text-transform:uppercase;cursor:pointer}",
        "button:hover{filter:brightness(.9)}",
        "button:focus-visible,a:focus-visible{outline:1px solid #ece9e4;outline-offset:3px}",
        "a{color:#ece9e4;text-underline-offset:.22em}",
        "p.error{color:#f2b8a2}",
    ]
)


__all__ = ["choose_password_page", "link_problem_page", "page", "unavailable_page"]
