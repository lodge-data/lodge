import json
from contextlib import contextmanager
from unittest.mock import Mock

import httpx
import pytest
from lodge_egress import FetchResult

from backend.core.connectors.writers import ConnectorWriteError, get_writer, validate_write
from backend.core.connectors.writers.connection import WriteConnection


def connection(monkeypatch, module, config, secrets):
    grant = Mock(return_value=WriteConnection(config, secrets, False))
    monkeypatch.setattr("backend.core.connectors.providers." + module + ".write_connection", grant)
    return grant


def send(writer, context, kind, op, record):
    validate_write(writer, kind, op, record)
    return writer.write(context, record_type=kind, operation=op, record=record, request_id="r")


def test_workday_tenant_alias_and_parent(monkeypatch, write_context):
    grant = connection(
        monkeypatch,
        "workday_writeback",
        {
            "hostname": "wd2-impl-services1.workday.com",
            "tenant": "demo",
            "alias": "spaces",
            "parent_ids": ["Employee_ID=20"],
        },
        {"access_token": "test"},
    )
    transport = Mock(return_value=FetchResult(200, "", {}, b'{"ok":"OK"}'))
    monkeypatch.setattr("backend.core.connectors.writers.tenant_http.fetch", transport)
    writer = get_writer("workday")
    record = {
        "parent": "Employee_ID=20",
        "fields": {"amount": {"currency": "USD", "value": "9.00"}},
    }
    assert send(writer, write_context, "CustomObject", "update", record)["ok"] == "OK"
    assert transport.call_args.args[0].endswith("/demo/customObjects/spaces/Employee_ID=20")
    assert json.loads(transport.call_args.kwargs["body"]) == record["fields"]
    grant.assert_called_with(write_context, "workday", "workday.CustomObject.update")
    with pytest.raises(ConnectorWriteError, match="outside"):
        send(
            writer, write_context, "CustomObject", "update", {**record, "parent": "Employee_ID=21"}
        )
    transport.assert_called_once()


def test_sap_reuses_csrf_session(monkeypatch, write_context):
    connection(monkeypatch, "sap_writeback", {"system": "test-api"}, {"access_token": "test"})
    requests = []

    def handle(req):
        requests.append(req)
        if req.method == "GET":
            return httpx.Response(
                200,
                headers={"x-csrf-token": "test-csrf", "set-cookie": "sid=example; Path=/; Secure"},
            )
        assert req.headers["Cookie"] == "sid=example"
        assert req.headers["x-csrf-token"] == "test-csrf"
        assert json.loads(req.content) == {"Supplier": "42"}
        return httpx.Response(201, json={"PurchaseOrder": "41001"})

    real_client = httpx.Client
    monkeypatch.setattr(
        "backend.core.connectors.providers.sap_writeback.httpx.Client",
        lambda **kw: real_client(**kw, transport=httpx.MockTransport(handle)),
    )
    assert send(
        get_writer("sap_s4hana"),
        write_context,
        "PurchaseOrder",
        "create",
        {"order": {"Supplier": "42"}},
    ) == {"PurchaseOrder": "41001"}
    assert [r.method for r in requests] == ["GET", "POST"]


@pytest.mark.parametrize("provider", ["dynamodb", "cosmos_db"])
def test_document_create_uses_provider_no_overwrite_semantics(monkeypatch, write_context, provider):
    config = (
        {"region": "us-east-1", "collection": "orders"}
        if provider == "dynamodb"
        else {"account": "demo", "database": "sales", "collection": "orders"}
    )
    grant = connection(monkeypatch, "document_database_writeback", config, {})
    fake = Mock()

    @contextmanager
    def client(*args):
        yield fake

    monkeypatch.setattr(
        "backend.core.connectors.providers.document_database_writeback.collection_client", client
    )
    if provider == "dynamodb":
        fake.describe_table.return_value = {
            "Table": {
                "KeySchema": [
                    {"AttributeName": "pk", "KeyType": "HASH"},
                    {"AttributeName": "sk", "KeyType": "RANGE"},
                ]
            }
        }
        document = {"pk": {"S": "a"}, "sk": {"N": "1"}, "bin": {"B": "YQ=="}}
    else:
        document = {"id": "a", "partition": "p"}
        fake.create_item.return_value = {"id": "a", "_etag": "v1"}
    result = send(get_writer(provider), write_context, "Item", "create", {"document": document})
    if provider == "dynamodb":
        assert result["id"] == {"pk": {"S": "a"}, "sk": {"N": "1"}}
        assert fake.put_item.call_args.kwargs["ConditionExpression"] == "attribute_not_exists(#pk)"
        assert fake.put_item.call_args.kwargs["Item"]["bin"] == {"B": b"a"}
    else:
        assert result == {"id": "a", "etag": "v1"}
        fake.create_item.assert_called_once_with(body=document)
    grant.assert_called_once_with(write_context, provider, f"{provider}.Item.create")


@pytest.mark.parametrize(
    ("provider", "host", "kind", "reply", "field"),
    [
        (
            "salesforce",
            "test.my.salesforce.com",
            "Case",
            {"id": "500123", "success": True},
            "Subject",
        ),
        (
            "servicenow",
            "test.service-now.com",
            "Incident",
            {"result": {"sys_id": "aa21"}},
            "short_description",
        ),
    ],
)
def test_service_record_creation(monkeypatch, write_context, provider, host, kind, reply, field):
    connection(monkeypatch, "collaboration_writeback", {"hostname": host}, {"access_token": "test"})
    transport = Mock(return_value=FetchResult(201, "", {}, json.dumps(reply).encode()))
    monkeypatch.setattr("backend.core.connectors.writers.tenant_http.fetch", transport)
    result = send(get_writer(provider), write_context, kind, "create", {"summary": "Printer"})
    assert result["id"] in {"500123", "aa21"}
    assert json.loads(transport.call_args.kwargs["body"]) == {field: "Printer"}


@pytest.mark.parametrize(
    ("provider", "kind", "config", "secrets", "record", "path"),
    [
        (
            "github",
            "Issue",
            {"repos": ["acme/app"]},
            {"personal_access_token": "test"},
            {"repository": "acme/app", "title": "Printer"},
            "/repos/acme/app/issues",
        ),
        (
            "notion",
            "Page",
            {},
            {"access_token": "test"},
            {"parent": "a0000158-0000-4000-8000-000000000158", "title": "Work"},
            "/v1/pages",
        ),
        (
            "onedrive",
            "Folder",
            {"drive_id": "abc", "folder_id": "def"},
            {"access_token": "test"},
            {"name": "Reports"},
            "/drives/abc/items/def/children",
        ),
    ],
)
def test_scoped_create_filters_provider_receipt(
    monkeypatch, write_context, provider, kind, config, secrets, record, path
):
    connection(monkeypatch, "collaboration_writeback", config, secrets)
    transport = Mock(return_value=FetchResult(201, "", {}, b'{"id":"123","downloadUrl":"private"}'))
    monkeypatch.setattr("backend.core.connectors.writers.tenant_http.fetch", transport)
    assert send(get_writer(provider), write_context, kind, "create", record) == {"id": "123"}
    assert transport.call_args.args[0].endswith(path)
    write_context.before_write.assert_called_once()


@pytest.mark.parametrize(
    "provider,kind,op,config,secrets,record,status,payload",
    [
        (
            "epicor",
            "Row",
            "update",
            {"baq_url": "https://example.org/api/v2/odata/C/BaqSvc/T/Data", "primary_keys": ["pk"]},
            {"api_key": "test", "username": "erp", "password": "test"},
            {"row": {"pk": 1, "Description": "Change"}},
            204,
            None,
        ),
        (
            "paperless_parts",
            "Quote",
            "update",
            {"streams": ["quotes"]},
            {"api_token": "test"},
            {"number": "9", "revision": "0", "status": "lost"},
            200,
            {"number": 9, "revision_number": 0, "status": "lost"},
        ),
        (
            "sysml_v2",
            "Element",
            "create",
            {
                "base_url": "https://model.example.org",
                "project_id": "cccccccc-0000-4000-8000-000000000016",
                "branch_id": "a0000164-0000-4000-b000-000000000164",
            },
            {"bearer_token": "test"},
            {
                "previous_commit": "cccccccc-0000-4000-8000-000000000004",
                "element": {"@type": "PartDefinition", "name": "part"},
            },
            201,
            {"@id": "new"},
        ),
        (
            "google_directory",
            "Alias",
            "create",
            {},
            {"access_token": "test"},
            {"user_id": "123", "alias": "alias@example.org"},
            201,
            {"id": "123", "alias": "alias@example.org"},
        ),
        (
            "jira",
            "Issue",
            "create",
            {"site_url": "https://test.atlassian.net", "project_keys": ["TEST"]},
            {"email": "a@example.org", "api_token": "test"},
            {"project": "TEST", "issue_type": "1", "summary": "Summary"},
            201,
            {"id": "123", "key": "TEST-1"},
        ),
        (
            "wikidata",
            "Label",
            "update",
            {"editable_items": ["Q24"]},
            {"publishing_token": "test"},
            {"item": "Q24", "language": "en", "revision": "27", "label": "Reviewed"},
            200,
            "Reviewed",
        ),
    ],
)
def test_provider_actions_use_the_reviewed_grant_and_fence(
    monkeypatch, write_context, provider, kind, op, config, secrets, record, status, payload
):
    grant = connection(monkeypatch, "collaboration_writeback", config, secrets)
    transport = Mock(
        return_value=FetchResult(status, "", {"etag": '"28"'}, json.dumps(payload).encode())
    )
    monkeypatch.setattr("backend.core.connectors.writers.tenant_http.fetch", transport)
    assert send(get_writer(provider), write_context, kind, op, record)
    grant.assert_called_once_with(write_context, provider, f"{provider}.{kind}.{op}")
    write_context.before_write.assert_called_once()
    transport.assert_called_once()


@pytest.mark.parametrize("provider", ["s3", "azure_blob"])
def test_storage_creation_and_conditional_update(monkeypatch, write_context, provider):
    from azure.core import MatchConditions

    import backend.core.connectors.providers.object_writeback as storage

    config = {
        "prefix": "out/",
        "bucket": "bucket",
        "container": "files",
        "allow_object_writes": True,
    }
    connection(monkeypatch, "object_writeback", config, {})
    src = Mock()
    client = Mock()
    etag = '"id"' if provider == "s3" else "0x12AB"
    src.provider.build_client_sync.return_value = client
    src.provider.build_container_client_sync.return_value = client
    client.put_object.return_value = {"ETag": etag}
    client.upload_blob.return_value = {"etag": etag}
    monkeypatch.setattr(
        storage, "S3Source" if provider == "s3" else "AzureBlobSource", lambda *args: src
    )
    writer = get_writer(provider)
    record = {"key": "out/one", "text": "content"}
    with pytest.raises(ConnectorWriteError):
        send(writer, write_context, "Object", "create", {**record, "key": "elsewhere"})
    write_context.before_write.assert_not_called()
    assert send(writer, write_context, "Object", "create", record)["etag"] == etag
    assert (
        send(writer, write_context, "Object", "update", {**record, "etag": etag})["key"]
        == record["key"]
    )
    if provider == "s3":
        assert [c.kwargs.get("IfNoneMatch") for c in client.put_object.call_args_list] == [
            "*",
            None,
        ]
        assert client.put_object.call_args.kwargs["IfMatch"] == etag
    else:
        assert client.upload_blob.call_args_list[0].kwargs["overwrite"] is False
        assert (
            client.upload_blob.call_args.kwargs["match_condition"] == MatchConditions.IfNotModified
        )


@pytest.mark.parametrize("provider", ["icloud_contacts", "bluesky", "reddit"])
def test_contact_and_publishing_transports(monkeypatch, write_context, provider):
    from unittest.mock import MagicMock

    from backend.core.connectors.providers import publication_writeback
    from backend.core.connectors.sources.icloud_contacts.source import ICloudContactsSource

    client = MagicMock()
    manager = MagicMock()
    manager.__enter__.return_value = client
    if provider == "icloud_contacts":
        uid = "cccccccc-0000-4000-8000-000000000014"
        connection(
            monkeypatch,
            "collaboration_writeback",
            {"addressbook_url": "https://contacts.icloud.com/books/team/"},
            {"apple_id": "test@example.org", "app_specific_password": "test"},
        )
        monkeypatch.setattr(ICloudContactsSource, "_client", lambda self: manager)
        client.put.return_value = httpx.Response(201, headers={"etag": '"rev"'})
        record = {"uid": uid, "name": "Doe, Jane", "email": "jane@example.org"}
        assert send(get_writer(provider), write_context, "Contact", "create", record)["uid"] == uid
        assert client.put.call_args.args[0].endswith("/books/team/" + uid + ".vcf")
        assert client.put.call_args.kwargs["headers"]["If-None-Match"] == "*"
        assert b"FN:Doe\\, Jane\r\n" in client.put.call_args.kwargs["content"]
    elif provider == "reddit":
        connection(
            monkeypatch,
            "collaboration_writeback",
            {"subreddits": ["work"]},
            {"publishing_token": "test"},
        )
        monkeypatch.setattr(publication_writeback.httpx, "Client", lambda **kw: manager)
        reply = {
            "json": {"errors": [], "data": {"name": "t3_abc", "url": "https://example.org/post"}}
        }
        client.post.return_value = httpx.Response(200, json=reply)
        record = {"subreddit": "work", "title": "Title", "text": "Body"}
        assert (
            send(get_writer(provider), write_context, "Post", "create", record)["name"] == "t3_abc"
        )
        assert client.post.call_args.kwargs["data"]["kind"] == "self"
    else:
        connection(
            monkeypatch,
            "collaboration_writeback",
            {"handles": ["test.bsky.social"]},
            {"publishing_token": "test"},
        )
        monkeypatch.setattr(publication_writeback.httpx, "Client", lambda **kw: manager)
        client.get.return_value = httpx.Response(
            200, json={"handle": "test.bsky.social", "did": "did:plc:test"}
        )
        transport = Mock(
            return_value=FetchResult(
                200, "", {}, b'{"uri":"at://did:plc:test/app.bsky.feed.post/123","cid":"cid"}'
            )
        )
        monkeypatch.setattr("backend.core.connectors.writers.tenant_http.fetch", transport)
        assert (
            send(get_writer(provider), write_context, "Post", "create", {"text": "Message"})["cid"]
            == "cid"
        )
        assert json.loads(transport.call_args.kwargs["body"])["repo"] == "did:plc:test"
    write_context.before_write.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["salesforce", "servicenow", "sap_s4hana", "workday"])
async def test_enterprise_sources_follow_provider_pages(monkeypatch, provider):
    from backend.core.connectors.sources import SourceRegistry

    configs = {
        "salesforce": {"hostname": "test.my.salesforce.com"},
        "servicenow": {"hostname": "test.service-now.com"},
        "sap_s4hana": {"system": "test-api"},
        "workday": {
            "hostname": "wd2-impl-services1.workday.com",
            "tenant": "demo",
            "alias": "spaces",
            "parent_ids": ["Employee_ID=20", "Employee_ID=21"],
        },
    }
    source = SourceRegistry.get(provider)({"access_token": "test"}, configs[provider])
    method = "get"
    if provider == "salesforce":
        pages = [
            {
                "records": [{"Id": "one"}],
                "done": False,
                "nextRecordsUrl": "/services/data/v61.0/query/test-2",
            },
            {"records": [{"Id": "two"}], "done": True},
        ]
        key = "Id"
    elif provider == "servicenow":
        # Table ACLs may filter a whole page. A next link still means keep going.
        method = "get_with_headers"
        pages = [
            (
                {"result": []},
                {"Link": f'<{source.api.endpoint}?sysparm_offset=200>; rel="next"'},
            ),
            ({"result": [{"sys_id": "one"}, {"sys_id": "two"}]}, {}),
        ]
        key = "sys_id"
    elif provider == "sap_s4hana":
        pages = [
            {
                "value": [{"PurchaseOrder": "one"}],
                "@odata.nextLink": source.api.endpoint + "?$skiptoken=2",
            },
            {"value": [{"PurchaseOrder": "two"}]},
        ]
        key = "PurchaseOrder"
    else:
        pages = [{"id": "one"}, {"id": "two"}]
        key = "id"
    transport = Mock(side_effect=pages)
    monkeypatch.setattr(source.api, method, transport)
    assert [row[key] async for row in source.records(source.stream_names[0])] == ["one", "two"]
    assert transport.call_count == 2


def test_dynamo_scan_preserves_composite_keys_and_binary_across_pages(monkeypatch):
    from backend.core.connectors.providers import document_databases

    client = Mock()
    client.describe_table.return_value = {
        "Table": {"KeySchema": [{"AttributeName": "pk"}, {"AttributeName": "sk"}]}
    }
    one = {"pk": {"S": "rows"}, "sk": {"B": b"a"}}
    two = {"pk": {"S": "rows"}, "sk": {"B": b"b"}}
    client.scan.side_effect = [{"Items": [one], "LastEvaluatedKey": one}, {"Items": [two]}]

    @contextmanager
    def collection(*args):
        yield client

    monkeypatch.setattr(document_databases, "collection_client", collection)
    pages = list(document_databases.scan_pages("dynamodb", {"collection": "items"}, {}, None))
    assert [json.loads(p[0]["id"]) for p in pages] == [
        document_databases.wire_values(one),
        document_databases.wire_values(two),
    ]
    assert client.scan.call_args.kwargs["ExclusiveStartKey"] == one
