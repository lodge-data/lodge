"""Public i18n catalog endpoint.

  GET /api/i18n/locales
       Returns the metadata for every locale in
       :data:`SUPPORTED_LOCALES`. Unauthenticated — the login
       page locale picker reads this BEFORE the user signs in.
       Sorted by english name for deterministic output.

The frontend consumes this so adding a locale on the backend
(``SUPPORTED_LOCALES`` + a translation file) lights up the
picker without a coordinated frontend release.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter

from backend.modules.tenants.locales import LocaleMetadata, list_locale_catalog

logger = logging.getLogger(__name__)


router = APIRouter(prefix="/i18n", tags=["i18n"])


@router.get("/locales", response_model=list[LocaleMetadata])
def get_locale_catalog() -> list[LocaleMetadata]:
    """Return the supported-locale catalog. Unauth, deterministic
    order, no per-tenant scoping (the supported set is
    deployment-wide)."""
    return list_locale_catalog()


__all__ = ["router"]
