"""Library capabilities have their own purpose and expire with the live credential."""

import uuid

import pytest

from backend.core.auth.base import AuthUser
from backend.modules.library.transfers import download_tokens
from backend.modules.object_storage import signing
from backend.modules.object_storage.download_tokens import make_purpose_token
from backend.modules.object_storage.signing import InvalidTokenError


@pytest.mark.parametrize("credential_ttl", [37, 3600])
def test_library_token_preserves_exact_job_key_viewer_and_short_credential_expiry(
    monkeypatch, credential_ttl
):
    actor, job = uuid.uuid4(), uuid.uuid4()
    binding = {"viewer": str(actor), "credential": "verified-session"}
    key = f"library/transfers/{job}/{uuid.uuid4()}.zip"
    now = [1000]
    monkeypatch.setattr(signing.time, "time", lambda: now[0])
    monkeypatch.setattr(download_tokens, "object_signing_secret", lambda: "unit-secret")
    monkeypatch.setattr(download_tokens, "capture_viewer_binding", lambda user: binding)
    monkeypatch.setattr(
        download_tokens, "binding_ttl", lambda captured, maximum: min(credential_ttl, maximum)
    )
    user = AuthUser(user_id=str(actor), email="reader@example.test", display_name="Reader")
    url = download_tokens.issue_library_download_url(job, user, key)
    token = url.removeprefix("/api/library-downloads/")
    assert download_tokens.verify_library_download_token(token) == {
        "job_id": str(job),
        "key": key,
        "binding": binding,
    }
    now[0] += min(credential_ttl, 300) + 1
    with pytest.raises(InvalidTokenError):
        download_tokens.verify_library_download_token(token)


def test_library_token_cannot_redeem_a_different_signed_object_purpose(monkeypatch):
    monkeypatch.setattr(download_tokens, "object_signing_secret", lambda: "unit-secret")
    claims = {"job_id": str(uuid.uuid4()), "key": "library/original.zip", "binding": {}}
    token = make_purpose_token(
        claims,
        prefix=download_tokens.PREFIX,
        purpose=b"lodge-resource-download-v2",
        secret="unit-secret",
        expires_in_seconds=300,
    )
    with pytest.raises(InvalidTokenError):
        download_tokens.verify_library_download_token(token)
