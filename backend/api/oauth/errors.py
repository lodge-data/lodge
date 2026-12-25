"""OAuth protocol errors (RFC 6749 section 5.2, RFC 7591 section 3.2.2)."""

from __future__ import annotations

from fastapi.responses import JSONResponse

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class OAuthError(Exception):
    """An error the client sees as ``{"error", "error_description"}``."""

    def __init__(self, error: str, description: str, *, status_code: int = 400) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.status_code = status_code

    def response(self) -> JSONResponse:
        headers = dict(NO_STORE)
        if self.status_code == 401:
            headers["WWW-Authenticate"] = 'Basic realm="lodge-oauth"'
        return JSONResponse(
            status_code=self.status_code,
            content={"error": self.error, "error_description": self.description},
            headers=headers,
        )


__all__ = ["NO_STORE", "OAuthError"]
