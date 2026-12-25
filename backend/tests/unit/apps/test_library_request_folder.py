"""An explicit upload destination cannot silently turn into an open-root upload."""

import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core.middleware.library_context import get_library_folder
from backend.core.middleware.tenant_context import TenantContextMiddleware


def test_invalid_destination_is_rejected_before_creation_and_context_is_request_local() -> None:
    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    created = []

    @app.post("/create")
    def create():
        created.append(get_library_folder())
        return {"folder": str(get_library_folder()) if get_library_folder() else None}

    folder = uuid.uuid4()
    with TestClient(app) as client:
        refused = client.post("/create", headers={"X-Lodge-Library-Folder": "bad-destination"})
        assert refused.status_code == 422
        assert not created
        assert client.post("/create", headers={"X-Lodge-Library-Folder": str(folder)}).json() == {
            "folder": str(folder)
        }
        assert client.post("/create").json() == {"folder": None}
    assert created == [folder, None]
    assert get_library_folder() is None
