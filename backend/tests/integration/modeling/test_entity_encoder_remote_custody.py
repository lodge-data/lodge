"""Remote ANN cannot disclose vectors or query a cache after source revocation."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from backend.modules.ontology.identity_resolution.candidates import remote_ann
from backend.tests.integration.access.test_model_snapshot_access import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    native_storage as native_storage,
)
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.integration.modeling.test_entity_encoder_consumed_context import (
    _ann,
    _inference_body_reads,
    _setup,
)
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


@pytest.mark.parametrize("withdrawal", ["payload", "cached_get"])
def test_remote_handoff_rechecks_actual_original_inputs_after_local_work_or_get(
    encoder_access, monkeypatch, withdrawal
):
    f = encoder_access
    _setup(f, monkeypatch)
    bodies = _inference_body_reads(f, monkeypatch)
    captured = []
    metadata = remote_ann._load_embedding_metadata
    payload = remote_ann._load_vector_bytes

    def load_metadata(*args, **kwargs):
        rows = metadata(*args, **kwargs)
        captured.extend(rows)
        return rows

    def load_payload(*args, **kwargs):
        result = payload(*args, **kwargs)
        assert result
        f.grant(f.world.f.first, f.world.f.second)
        return result

    uploads = Mock(side_effect=AssertionError("Withdrawn inputs cannot be uploaded"))
    searches = Mock(side_effect=AssertionError("Withdrawn inputs cannot query a saved index"))

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, _url):
            if withdrawal == "cached_get":
                f.grant(f.world.f.first, f.world.f.second)
                return SimpleNamespace(
                    status_code=200,
                    json=lambda: {
                        "digest": remote_ann._metadata_digest(captured),
                        "count": len(captured),
                    },
                )
            return SimpleNamespace(status_code=404)

        def put(self, *args, **kwargs):
            return uploads(*args, **kwargs)

        def post(self, *args, **kwargs):
            return searches(*args, **kwargs)

    monkeypatch.setattr(remote_ann, "_load_embedding_metadata", load_metadata)
    if withdrawal == "payload":
        monkeypatch.setattr(remote_ann, "_load_vector_bytes", load_payload)
    monkeypatch.setattr(remote_ann.httpx, "Client", Client)
    f.config = {
        **f.config,
        "embedding_ann_backend": "remote",
        "embedding_base_url": "https://ann.example.test",
    }
    with pytest.raises(HTTPException) as denied:
        _ann(f, monkeypatch)
    assert denied.value.status_code == 403
    assert bodies.call_count == 2
    uploads.assert_not_called()
    searches.assert_not_called()
