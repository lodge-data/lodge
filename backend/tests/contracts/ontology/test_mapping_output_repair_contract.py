"""The public repair boundary requires authority, a current preview, and scoped inputs."""

import uuid

import pytest
from tests.integration.network.test_mapping_output_repair import prepare

from backend.models.tenants.tenants import Tenant
from backend.modules.ontology.tabular_mapping.output_repair_plan import REPAIR


@pytest.fixture(autouse=True)
def active_tenant(db_session, project):
    if db_session.get(Tenant, project.tenant_id) is None:
        db_session.add(
            Tenant(
                id=project.tenant_id,
                name="Repair test",
                slug=f"repair-{uuid.uuid4().hex}",
                status="active",
            )
        )
        db_session.commit()


def test_api_preview_queue_and_cancel_are_audited(admin_client, db_session, project, monkeypatch):
    from backend.api.tabular_ontology import repairs

    table, mapping, _ = prepare(db_session, project, monkeypatch)
    offered = []
    monkeypatch.setattr(
        repairs, "_dispatch_materialization_runs", lambda pending: offered.extend(pending)
    )
    path = f"/api/ontology/tabular/mappings/{mapping.id}"
    response = admin_client.post(path + "/repair-preview", json={"ordinals": [0]})
    assert response.status_code == 200, response.text
    assert response.json()["relationships"] == 1
    stale = admin_client.post(
        path + "/repair-runs", json={"ordinals": [0], "preview_token": "stale"}
    )
    assert stale.status_code == 409
    created = admin_client.post(
        path + "/repair-runs", json={"ordinals": [0], "preview_token": response.json()["token"]}
    )
    assert created.status_code == 200, created.text
    run = created.json()
    assert run["actor_id"] and run["execution_options"][REPAIR]["parent_id"]
    assert offered[0][0] == uuid.UUID(run["id"])
    cancelled = admin_client.post(f"/api/ontology/tabular/materialization-runs/{run['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["cancel_requested_at"] or cancelled.json()["status"] == "cancelled"


def test_regular_user_cannot_repair_another_project(user_client, db_session, project, monkeypatch):
    _, mapping, _ = prepare(db_session, project, monkeypatch)
    for endpoint in ("repair-preview", "repair-runs"):
        response = user_client.post(
            f"/api/ontology/tabular/mappings/{mapping.id}/{endpoint}", json={"ordinals": [0]}
        )
        assert response.status_code in (403, 404), response.text


def test_summary_preview_pins_choices_and_retains_audit(
    admin_client, db_session, project, monkeypatch
):
    from tests.integration.network.test_mapping_summary_repair import prepare as prepare_summary

    from backend.api.tabular_ontology import repairs

    table, _, mapping, _, _ = prepare_summary(db_session, project, monkeypatch)
    monkeypatch.setattr(repairs, "_dispatch_materialization_runs", lambda pending: None)
    path = f"/api/ontology/tabular/mappings/{mapping.id}"
    body = {"kind": "summaries", "summaries": {"score": "sum"}}
    preview = admin_client.post(path + "/repair-preview", json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["bundles"] == 1
    assert preview.json()["relationships"] == 0
    stale = admin_client.post(
        path + "/repair-runs",
        json={
            **body,
            "summaries": {"score": "max"},
            "preview_token": preview.json()["token"],
        },
    )
    assert stale.status_code == 409
    created = admin_client.post(
        path + "/repair-runs",
        json={
            **body,
            "preview_token": preview.json()["token"],
        },
    )
    assert created.status_code == 200, created.text
    run = created.json()
    assert run["actor_id"]
    plan = run["execution_options"][REPAIR]
    assert plan["summaries"] == {"score": "sum"}
    assert plan["source_transaction_id"] == str(table.live_transaction_id)
    assert plan["before_config"]["time_series_properties"][0]["shadow"] == "mean"


@pytest.mark.parametrize("choices", [{"unknown": "sum"}, {"score": "mean"}])
def test_summary_repair_rejects_unknown_or_unchanged_choices(
    admin_client,
    db_session,
    project,
    monkeypatch,
    choices,
):
    from tests.integration.network.test_mapping_summary_repair import prepare as prepare_summary

    _, _, mapping, _, _ = prepare_summary(db_session, project, monkeypatch)
    response = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/repair-preview",
        json={"kind": "summaries", "summaries": choices},
    )
    assert response.status_code == 409
