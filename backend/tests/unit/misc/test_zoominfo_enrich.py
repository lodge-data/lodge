"""ZoomInfo enrichment: preview, limit, approval-path writes, and credit-safe retries."""

import pytest
from sqlmodel import select

from backend.core.connectors.providers.rest_api import categorize
from backend.core.connectors.providers.zoominfo.writeback import ZoomInfoWriter
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.zoominfo import enriched_contact_rows
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    get_writer,
    write_action,
    write_actions,
    write_preview,
    write_record,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt
from backend.tests.unit.misc.rest_provider_fakes import ProviderRouter, Route, body
from backend.tests.unit.misc.zoominfo_fakes import (
    PASSWORD_CREDENTIALS,
    USERNAME,
    fresh_tokens,  # noqa: F401
    install,
    sign_in,
    zi,
)

ENRICH = "/enrich/contact"
FIRST, SECOND, THIRD = "100000001", "100000002", "100000003"


def connection(db_session, project, config=None, credentials=PASSWORD_CREDENTIALS):
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="zoominfo",
        display_name="ZoomInfo",
        config_json={"searches": "[]", **(config or {})},
        credentials_encrypted=encrypt_credentials(credentials),
        status="active",
    )
    db_session.add(connector)
    db_session.commit()
    return connector


def context(session_factory, project, connector):
    return WriteContext(
        session_factory=session_factory,
        connector_id=connector.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        background=True,
    )


def enrich(name):
    return Route("POST", ENRICH, body=zi(name))


def enrich_one(session_factory, project, connector, ids, key="run-1"):
    writer = ZoomInfoWriter()
    record = {"person_ids": ids}
    return write_record(
        writer,
        context(session_factory, project, connector),
        record_type="Contact",
        operation="enrich",
        record=record,
        key=writer.receipt_key(
            record_type="Contact", operation="enrich", record=record, target_key=key
        ),
    )


def receipts(db_session, project):
    db_session.expire_all()
    return db_session.exec(
        select(ConnectorWritebackReceipt).where(ConnectorWritebackReceipt.project_id == project.id)
    ).all()


def test_enrichment_is_a_registered_write_with_its_own_grant():
    assert write_actions("zoominfo") == ["zoominfo.Contact.enrich"]
    assert get_writer("zoominfo").record_types[0].as_dict()["action_labels"] == {
        "enrich": "Spend ZoomInfo credits to enrich contacts"
    }


def test_preview_states_the_count_and_the_most_credits_it_can_spend(
    db_session, session_factory, project
):
    connector = connection(db_session, project, {"max_enrich_per_run": 3})

    preview = write_preview(
        ZoomInfoWriter(),
        context(session_factory, project, connector),
        record_type="Contact",
        operation="enrich",
        record={"person_ids": [FIRST, SECOND]},
    )

    assert preview["records_to_enrich"] == 2
    assert preview["credits_at_most"] == 2
    assert preview["per_run_limit"] == 3
    assert preview["summary"].startswith("Enrich 2 contacts in ZoomInfo. This spends up to 2 ")
    assert "email" in preview["fields_returned"]


def test_preview_uses_the_singular_for_one_contact(db_session, session_factory, project):
    connector = connection(db_session, project)

    preview = write_preview(
        ZoomInfoWriter(),
        context(session_factory, project, connector),
        record_type="Contact",
        operation="enrich",
        record={"person_ids": [FIRST]},
    )

    assert preview["summary"].startswith("Enrich 1 contact in ZoomInfo.")
    assert preview["per_run_limit"] == 25


def test_a_batch_over_the_limit_is_refused_in_the_preview_and_at_send_time_with_nothing_spent(
    db_session, session_factory, project, monkeypatch
):
    connector = connection(db_session, project, {"max_enrich_per_run": 2})
    router = ProviderRouter([])
    install(router, monkeypatch)
    ids = [FIRST, SECOND, THIRD]

    with pytest.raises(
        ConnectorWriteError, match="names 3 contacts, over this connection's limit of 2"
    ):
        write_preview(
            ZoomInfoWriter(),
            context(session_factory, project, connector),
            record_type="Contact",
            operation="enrich",
            record={"person_ids": ids},
        )
    with pytest.raises(ConnectorWriteError, match="no credits were spent"):
        enrich_one(session_factory, project, connector, ids)

    assert router.requests == []


@pytest.mark.parametrize("limit", [0, 1001, "5", True, 2.5])
def test_an_invalid_connection_limit_refuses_every_enrichment(
    db_session, session_factory, project, limit
):
    connector = connection(db_session, project, {"max_enrich_per_run": limit})
    with pytest.raises(ConnectorWriteError, match="limit must be a whole number from 1 to 1000"):
        write_preview(
            ZoomInfoWriter(),
            context(session_factory, project, connector),
            record_type="Contact",
            operation="enrich",
            record={"person_ids": [FIRST]},
        )


@pytest.mark.parametrize(
    ("record", "message"),
    [
        ({}, "person_ids must list at least one"),
        ({"person_ids": []}, "person_ids must list at least one"),
        ({"person_ids": ["abc"]}, "ZoomInfo contact id"),
        ({"person_ids": [True]}, "ZoomInfo contact id"),
        ({"person_ids": [FIRST, FIRST]}, "more than once"),
        ({"person_ids": [FIRST], "email": "a@b.com"}, "takes only person_ids"),
        ({"person_id": 100000001}, "must be text"),
        ({"person_id": FIRST, "x": 1}, "takes only person_id"),
    ],
)
def test_malformed_enrichment_records_are_refused(record, message):
    with pytest.raises(ConnectorWriteError, match=message):
        ZoomInfoWriter().validate("Contact", "enrich", record)


def test_a_batch_redeems_each_contact_once_and_returns_the_details(
    db_session, session_factory, project, monkeypatch
):
    connector = connection(db_session, project)
    router = ProviderRouter([sign_in(), enrich("enrich_100000001"), enrich("enrich_100000002")])
    install(router, monkeypatch)

    result = enrich_one(session_factory, project, connector, [FIRST, SECOND])

    sent = router.sent("POST", ENRICH)
    assert [body(request)["matchPersonInput"] for request in sent] == [
        [{"personId": FIRST}],
        [{"personId": SECOND}],
    ]
    assert "email" in body(sent[0])["outputFields"]
    assert sent[0].headers["Authorization"] == "Bearer jwt-1"
    assert len(router.sent("POST", "/authenticate")) == 1
    assert result["requested_count"] == 2 and result["matched_count"] == 2
    assert [c["email"] for c in result["contacts"]] == [
        "person.one@example.com",
        "person.two@example.com",
    ]
    assert result["account"] == f"zoominfo:{USERNAME}"
    assert len(receipts(db_session, project)) == 3  # one per contact plus the batch


def test_a_retried_batch_never_spends_credits_again(
    db_session, session_factory, project, monkeypatch
):
    connector = connection(db_session, project)
    router = ProviderRouter([sign_in(), enrich("enrich_100000001"), enrich("enrich_100000002")])
    install(router, monkeypatch)

    first = enrich_one(session_factory, project, connector, [FIRST, SECOND])
    retry = enrich_one(session_factory, project, connector, [FIRST, SECOND])
    reordered = enrich_one(session_factory, project, connector, [SECOND, FIRST])

    assert first == retry
    assert reordered["matched_count"] == 2
    assert len(router.sent("POST", ENRICH)) == 2


def test_an_overlapping_batch_only_spends_on_contacts_not_yet_redeemed(
    db_session, session_factory, project, monkeypatch
):
    connector = connection(db_session, project)
    router = ProviderRouter(
        [
            sign_in(),
            enrich("enrich_100000001"),
            enrich("enrich_100000002"),
            enrich("enrich_100000003"),
        ]
    )
    install(router, monkeypatch)

    enrich_one(session_factory, project, connector, [FIRST, SECOND], key="monday")
    overlap = enrich_one(session_factory, project, connector, [SECOND, THIRD], key="tuesday")

    assert len(router.sent("POST", ENRICH)) == 3
    assert body(router.sent("POST", ENRICH)[2])["matchPersonInput"] == [{"personId": THIRD}]
    assert overlap["matched_count"] == 2


def test_a_batch_that_fails_midway_resumes_without_respending_what_was_redeemed(
    db_session, session_factory, project, monkeypatch
):
    connector = connection(db_session, project)
    router = ProviderRouter(
        [
            sign_in(),
            enrich("enrich_100000001"),
            Route("POST", ENRICH, status=500, body={"success": False, "message": "boom"}),
        ]
    )
    install(router, monkeypatch)

    with pytest.raises(ConnectorWriteError, match="HTTP 500"):
        enrich_one(session_factory, project, connector, [FIRST, SECOND])
    router.routes.append(enrich("enrich_100000002"))
    result = enrich_one(session_factory, project, connector, [FIRST, SECOND])

    assert result["matched_count"] == 2
    sent = [body(r)["matchPersonInput"][0]["personId"] for r in router.sent("POST", ENRICH)]
    assert sent == [FIRST, SECOND, SECOND]
    batch = [r for r in receipts(db_session, project) if "person_ids" in r.request["record"]][0]
    assert batch.response["matched_count"] == 2


def test_a_second_connection_to_the_same_account_shares_the_receipts(
    db_session, session_factory, project, monkeypatch
):
    first = connection(db_session, project)
    second = connection(db_session, project)
    router = ProviderRouter([sign_in(), enrich("enrich_100000001")])
    install(router, monkeypatch)

    enrich_one(session_factory, project, first, [FIRST])
    enrich_one(session_factory, project, second, [FIRST], key="other-run")

    assert len(router.sent("POST", ENRICH)) == 1


def test_a_contact_with_no_match_is_reported_and_not_asked_for_again(
    db_session, session_factory, project, monkeypatch
):
    connector = connection(db_session, project)
    router = ProviderRouter([sign_in(), enrich("enrich_no_match")])
    install(router, monkeypatch)

    result = enrich_one(session_factory, project, connector, [SECOND])
    enrich_one(session_factory, project, connector, [SECOND])

    assert result["matched_count"] == 0 and result["unmatched_person_ids"] == [SECOND]
    assert result["contacts"] == []
    assert len(router.sent("POST", ENRICH)) == 1


def test_enrichment_errors_keep_zoominfos_reason_on_the_receipt_and_categorize(
    db_session, session_factory, project, monkeypatch
):
    connector = connection(db_session, project)
    router = ProviderRouter(
        [sign_in(), Route("POST", ENRICH, status=400, body=zi("error_enrich_limit"))]
    )
    install(router, monkeypatch)

    with pytest.raises(ConnectorWriteError, match="Exceeded the max limit to enrich") as error:
        enrich_one(session_factory, project, connector, [FIRST])

    assert error.value.status_code == 400
    [leaf, _batch] = sorted(
        receipts(db_session, project), key=lambda r: "person_id" not in r.request["record"]
    )
    assert leaf.response is None
    assert leaf.last_failure["status_code"] == 400
    assert leaf.last_failure["response"]["message"].startswith("Exceeded the max limit")


@pytest.mark.parametrize(
    ("status", "kind"),
    [(403, ConnectorErrorKind.PERMISSION_DRIFT), (429, ConnectorErrorKind.RATE_LIMITED)],
)
def test_enrichment_failures_categorize_for_retry_policy(
    db_session, session_factory, project, monkeypatch, status, kind
):
    from backend.core.connectors.providers.zoominfo.client import ZOOMINFO

    assert categorize(ZOOMINFO.fail("no", status_code=status)).kind == kind


def test_a_stale_token_during_enrichment_signs_in_again_before_resending(
    db_session, session_factory, project, monkeypatch
):
    connector = connection(db_session, project)
    router = ProviderRouter(
        [
            sign_in(),
            Route("POST", ENRICH, status=401, body=zi("authenticate_rejected")),
            sign_in("authenticate_second"),
            enrich("enrich_100000001"),
        ]
    )
    install(router, monkeypatch)

    enrich_one(session_factory, project, connector, [FIRST])

    sent = router.sent("POST", ENRICH)
    assert [r.headers["Authorization"] for r in sent] == ["Bearer jwt-1", "Bearer jwt-2"]


def test_the_grant_checked_for_each_request_is_the_enrich_action(
    db_session, session_factory, project, monkeypatch
):
    from backend.core.connectors.writers import connection as write_connection_module

    connector = connection(db_session, project)
    router = ProviderRouter([sign_in(), enrich("enrich_100000001")])
    install(router, monkeypatch)
    actions = []
    original = write_connection_module.load_connector_credentials

    def recording(session, current, **kwargs):
        actions.append(kwargs["action"])
        return original(session, current, **kwargs)

    monkeypatch.setattr(write_connection_module, "load_connector_credentials", recording)

    enrich_one(session_factory, project, connector, [FIRST])

    assert set(actions) == {write_action("zoominfo", "Contact", "enrich")}


def test_connection_in_another_project_is_refused(db_session, session_factory, project):
    import uuid

    connector = connection(db_session, project)
    foreign = WriteContext(
        session_factory=session_factory,
        connector_id=connector.id,
        project_id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        actor_id=None,
        background=True,
    )
    with pytest.raises(ConnectorWriteError, match="unavailable in this project"):
        write_preview(
            ZoomInfoWriter(),
            foreign,
            record_type="Contact",
            operation="enrich",
            record={"person_ids": [FIRST]},
        )


def test_receipt_keys_make_one_contact_one_receipt_and_one_batch_one_key():
    writer = ZoomInfoWriter()

    def key(record, target="t"):
        return writer.receipt_key(
            record_type="Contact", operation="enrich", record=record, target_key=target
        )

    assert key({"person_id": FIRST}, "a") == key({"person_id": FIRST}, "b") == f"person:{FIRST}"
    assert key({"person_ids": [FIRST, SECOND]}) == key({"person_ids": [FIRST, SECOND]})
    assert key({"person_ids": [FIRST, SECOND]}) != key({"person_ids": [FIRST, THIRD]})
    assert key({"person_ids": [FIRST]}, "a") != key({"person_ids": [FIRST]}, "b")


def test_enriched_contacts_table_holds_only_matches_for_this_account(
    db_session, session_factory, project, monkeypatch
):
    connector = connection(db_session, project)
    other = connection(
        db_session, project, credentials={"username": "someone@else.com", "password": "pw"}
    )
    router = ProviderRouter(
        [
            sign_in(),
            enrich("enrich_100000001"),
            enrich("enrich_no_match"),
            Route("POST", "/authenticate", body=zi("authenticate_second")),
            enrich("enrich_100000003"),
        ]
    )
    install(router, monkeypatch)
    enrich_one(session_factory, project, connector, [FIRST, SECOND])
    enrich_one(session_factory, project, other, [THIRD])

    with session_factory() as session:
        rows = enriched_contact_rows(session, connector, f"zoominfo:{USERNAME}")

    assert [row["id"] for row in rows] == [FIRST]
    assert rows[0]["email"] == "person.one@example.com"
    assert rows[0]["enrichedAt"].endswith("+00:00")


def pipeline_config(connector, ids):
    return {
        "connector_type": "zoominfo",
        "connector_id": str(connector.id),
        "record_type": "Contact",
        "operation": "enrich",
        "record_key": "weekly-prospects",
        "record": {"person_ids": ids},
    }


def test_a_pipeline_review_shows_the_credit_cost_before_approval(
    db_session, session_factory, project, monkeypatch
):
    from backend.modules.managed_pipelines.runtime.connector_writeback import writeback_spec

    monkeypatch.setattr("backend.core.db.session.get_session", session_factory)
    connector = connection(db_session, project, {"max_enrich_per_run": 5})

    spec = writeback_spec(
        "connector_write", pipeline_config(connector, [FIRST, SECOND]), None, project=project
    )

    assert spec["preview"]["records_to_enrich"] == 2
    assert spec["preview"]["summary"].startswith("Enrich 2 contacts in ZoomInfo.")
    assert spec["record"] == {"person_ids": [FIRST, SECOND]}


def test_a_pipeline_step_over_the_limit_is_refused_when_it_is_queued(
    db_session, session_factory, project, monkeypatch
):
    from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
    from backend.modules.managed_pipelines.runtime.connector_writeback import writeback_spec

    monkeypatch.setattr("backend.core.db.session.get_session", session_factory)
    connector = connection(db_session, project, {"max_enrich_per_run": 1})

    with pytest.raises(ManagedPipelineValidationError, match="over this connection's limit of 1"):
        writeback_spec(
            "connector_write", pipeline_config(connector, [FIRST, SECOND]), None, project=project
        )
