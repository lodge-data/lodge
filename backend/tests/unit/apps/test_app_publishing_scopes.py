"""Sensitive app-publishing scopes cannot be granted by a credential."""

import pytest
from fastapi import HTTPException

from backend.api.api_keys.tenancy import require_interactive_merge_grant
from backend.core.auth.base import AuthUser


@pytest.mark.parametrize("scope", ["manage:external-apps", "manage:app-domains"])
def test_app_publishing_grants_require_a_signed_in_person(scope: str) -> None:
    user = AuthUser(user_id="user", email="person@example.com", display_name="Person")
    require_interactive_merge_grant(user, before=[], after=[scope])
    key_user = user.model_copy(update={"granted_scopes": ["manage:keys"]})
    with pytest.raises(HTTPException) as refused:
        require_interactive_merge_grant(key_user, before=[], after=[scope])
    assert refused.value.status_code == 403
    require_interactive_merge_grant(key_user, before=[scope], after=[])
