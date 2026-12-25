"""The actual copy receiver refuses changed identities, payloads and child rows."""

import hashlib
import json
import uuid

import pytest

from backend.core.tables.access.destination_rows import TableDestinationUnavailable
from backend.core.tables.transactions import copy_publication
from backend.core.tables.transactions.copy_table import copy_selected_table
from backend.tests.integration.tabular.test_table_destination_rows import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_destination_rows import copied_world as copied_world
from backend.tests.integration.tabular.test_table_destination_rows import field_schema as field_schema
from backend.tests.integration.tabular.test_table_destination_rows import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_table_destination_rows import native_storage as native_storage
from backend.tests.integration.tabular.test_table_destination_rows import world as world

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "changed",
    [
        "head",
        "manifest",
        "destination",
        "actor",
        "tenant",
        "transaction",
        "columns",
        "allocation",
        "destination_branch",
        "body_bytes",
        "root_field",
        "file_order",
        "file_owner",
        "schema",
        "artifact_count",
    ],
)
def test_actual_publication_rechecks_each_signed_identity_and_complete_body(
    copied_world, monkeypatch, changed
):
    w = copied_world
    sign = copy_publication.sign_auth_assertion
    with w.as_viewer() as viewer:
        execute = viewer.session.execute

        def intercept(statement, params=None, *args, **kwargs):
            if "lodge_publish_table_copy" in str(statement):
                params = dict(params)
                claim = json.loads(params["payload"])
                claim = {
                    k: v for k, v in claim.items() if k not in {"v", "aud", "iat", "exp", "nonce"}
                }
                if changed in {
                    "head",
                    "destination",
                    "actor",
                    "tenant",
                    "allocation",
                    "destination_branch",
                }:
                    claim[changed] = str(uuid.uuid4())
                elif changed == "manifest":
                    claim[changed] = "0" * 64
                elif changed == "transaction":
                    claim[changed] = "0"
                elif changed == "columns":
                    claim[changed] = ["id"]
                else:
                    body = json.loads(params["body"])
                    if changed == "root_field":
                        body["after"]["display_name"] = "Unapproved new name"
                    elif changed == "file_order":
                        body["files"][0]["file_order"] = 99
                    elif changed == "file_owner":
                        body["files"][0]["datatable_id"] = str(uuid.uuid4())
                    elif changed == "schema":
                        body["transaction"]["schema_snapshot"] = []
                    elif changed == "artifact_count":
                        body["artifacts"].append(body["artifacts"][0])
                    params["body"] = json.dumps(body, ensure_ascii=False, sort_keys=True)
                    if changed != "body_bytes":
                        claim["body_sha256"] = hashlib.sha256(params["body"].encode()).hexdigest()
                params["payload"], params["signature"] = sign(
                    "lodge-db:table-copy-publication", claim
                )
            return execute(statement, params, *args, **kwargs)

        monkeypatch.setattr(viewer.session, "execute", intercept)
        with pytest.raises(TableDestinationUnavailable):
            copy_selected_table(viewer.session, viewer.table, w.user, display_name="Changed copy")
        viewer.session.rollback()
