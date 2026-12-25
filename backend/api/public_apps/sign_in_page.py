"""What a hosted app's sign-in answer shows, reused for a minute per revision.

The 401 a sign-in publication answers without a valid credential carries what
the hosted page needs to render the app's own sign-in screen: for an app whose
users Lodge signs in (guests, or members of its organization) its mode and
title, the publisher's theme and logo, and for a guest app whether its guests
may sign in with Google. Every hosted app's answer also carries its "Built
with Lodge" badge, which the page shows whatever the sign-in mode.
"""

from __future__ import annotations

import copy
import threading
import time
import uuid
from collections import OrderedDict
from typing import Any

from backend.api.deps import get_session
from backend.api.public_apps.badge_read import badge_read
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.guests.google import google_sign_in_available
from backend.modules.public_apps import PublicAppScope, publication_presentation
from backend.modules.public_apps.access import ACCESS_GUEST_LINK, LODGE_ISSUED_MODES
from backend.modules.public_apps.service import APP_KIND_HOSTED

#: How long a sign-in page's theme, badge and Google offer are reused. The 401
#: that carries them is answered before admission control, so anyone holding
#: the link can ask for it as often as they like: it must not read the
#: database and the tenant's secrets each time.
SIGN_IN_PAGE_TTL_SECONDS = 60.0
_SIGN_IN_PAGE_ENTRIES = 1024
_sign_in_pages: OrderedDict[tuple[uuid.UUID, int | None, str], tuple[float, dict[str, Any]]] = (
    OrderedDict()
)
_sign_in_pages_lock = threading.Lock()


def sign_in_page_details(scope: PublicAppScope) -> dict[str, Any]:
    """The sign-in answer's page details for ``scope``; empty when it has none.

    An app whose users Lodge signs in gets the whole page, badge included. Any
    other app signs its users in on its own page, so its answer stays the
    uniform one that never varies by app.
    """

    if scope.mode in LODGE_ISSUED_MODES:
        return {"mode": scope.mode, "app_name": scope.app_name, **_stored_page(scope)}
    return {}


def _stored_page(scope: PublicAppScope) -> dict[str, Any]:
    key = (scope.publication_id, scope.revision, scope.mode)
    now = time.monotonic()
    with _sign_in_pages_lock:
        cached = _sign_in_pages.get(key)
        if cached is not None and now - cached[0] < SIGN_IN_PAGE_TTL_SECONDS:
            _sign_in_pages.move_to_end(key)
            stored = cached[1]
        else:
            stored = None
    if stored is None:
        stored = _read_page(scope)
        with _sign_in_pages_lock:
            _sign_in_pages[key] = (now, stored)
            _sign_in_pages.move_to_end(key)
            while len(_sign_in_pages) > _SIGN_IN_PAGE_ENTRIES:
                _sign_in_pages.popitem(last=False)
    return copy.deepcopy(stored)


def _read_page(scope: PublicAppScope) -> dict[str, Any]:
    page: dict[str, Any] = {}
    if scope.kind == APP_KIND_HOSTED:
        with get_session() as session, tenant_scope(scope.tenant_id):
            _css, page["theme"], page["logo"] = publication_presentation(
                session, scope.publication_id
            )
            badge = badge_read(session, scope)
            page["badge"] = badge.model_dump(mode="json") if badge is not None else None
    if scope.mode == ACCESS_GUEST_LINK:
        page["google_sign_in"] = google_sign_in_available(scope.tenant_id)
    return page


__all__ = ["SIGN_IN_PAGE_TTL_SECONDS", "sign_in_page_details"]
