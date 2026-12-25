"""Keep upload-route security rationales consistent with their boundary helper."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.core.auth import file_creation


def test_file_creation_rationales_describe_both_upload_authorities() -> None:
    snapshot = json.loads(Path(__file__).with_name("api_surface_inventory.json").read_text())
    routes = {
        key: entry
        for key, entry in snapshot.items()
        if "verify_file_creation" in entry.get("proof_helpers", {}).get("project_role", [])
    }
    assert routes
    authority = "verify_file_creation accepts project asset.upload or asset.write.content. "
    for key, entry in routes.items():
        rationale = entry["review_rationale"].lower()
        assert rationale.startswith(authority), key
        detail = rationale[len(authority) :]
        assert "asset.upload" not in detail and "asset.write.content" not in detail, key


@pytest.mark.parametrize(
    ("capabilities", "expected"),
    [
        ({"asset.upload"}, "asset.upload"),
        ({"asset.write.content"}, "asset.write.content"),
        ({"asset.upload", "asset.write.content"}, "asset.upload"),
        (set(), None),
    ],
)
def test_file_creation_helper_enforces_the_recorded_alternatives(
    monkeypatch, capabilities, expected
) -> None:
    authority = SimpleNamespace(can=capabilities.__contains__)
    monkeypatch.setattr(file_creation, "resolve_project_authz", lambda *_: authority)
    checked = []

    def enforce(_session, _project_id, _user, *, capability):
        checked.append(capability)
        if capability not in capabilities:
            raise HTTPException(403)

    monkeypatch.setattr(file_creation, "verify_project_access", enforce)
    if expected is None:
        with pytest.raises(HTTPException) as exc:
            file_creation.verify_file_creation(None, None, None)
        assert exc.value.status_code == 403
        assert checked == ["asset.write.content"]
    else:
        assert file_creation.verify_file_creation(None, None, None) is authority
        assert checked == [expected]
