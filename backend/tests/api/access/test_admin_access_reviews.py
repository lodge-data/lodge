"""The admin boundary exposes accountable review state without private evidence."""

import uuid

import pytest
from sqlalchemy import text

from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.tests.api.access.test_admin_access_api import _base, _scope_dimension
from backend.tests.api.access.test_admin_access_api import admin as admin


def _rule(admin, project):
    dimension = _scope_dimension(admin, project)
    result = admin.post(
        f"{_base(project)}/rules",
        json={
            "name": "Review policy",
            "definition": {
                "kind": "classification",
                "selector": {"asset_kinds": ["entity"]},
                "scopes": [
                    {
                        "dimension_id": dimension["id"],
                        "values": {"source": "constant", "values": ["team"]},
                    }
                ],
            },
        },
    )
    assert result.status_code == 201, result.text
    return result.json()


def _run(session, project):
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        strategy="deterministic_only",
    )
    session.add(contract)
    session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=1,
        entity_type_name="person",
        status="failed",
    )
    session.add(run)
    session.commit()
    return run.id


def test_identifier_review_is_queued_and_incomplete_evidence_cannot_be_approved(
    admin, project, db_session
):
    rule = _rule(admin, project)
    run = _run(db_session, project)
    sources = admin.get(f"{_base(project)}/resolution-sources?source_kind=claims")
    assert sources.status_code == 200, sources.text
    assert any(row["id"] == str(run) for row in sources.json()["sources"])
    base = f"{_base(project)}/rules/{rule['id']}/resolution-inputs"
    queued = admin.post(base, json={"expected_version": 1, "run_id": str(run)})
    assert queued.status_code == 200, queued.text
    review = queued.json()["id"]
    rows = admin.get(base)
    assert rows.status_code == 200, rows.text
    row = rows.json()["reviews"][0]
    assert (
        row["id"] == review and row["source_kind"] == "claims" and row["preview_status"] == "queued"
    )
    assert set(row).isdisjoint(
        {"rule_versions", "revision_snapshot", "facts", "before_row", "after_row"}
    )
    refused = admin.post(f"{base}/{review}/approve", json={"evidence_digest": "0" * 64})
    assert refused.status_code == 409, refused.text
    db_session.rollback()  # The HTTP fixture reuses one session across requests.
    cancelled = admin.post(f"{base}/{review}/revoke")
    assert cancelled.status_code == 200 and cancelled.json()["revoked"]


@pytest.mark.parametrize(
    "payload", [{}, {"run_id": str(uuid.uuid4()), "revision_id": str(uuid.uuid4())}]
)
def test_resolution_review_requires_one_exact_source(admin, project, payload):
    rule = _rule(admin, project)
    result = admin.post(
        f"{_base(project)}/rules/{rule['id']}/resolution-inputs",
        json={"expected_version": 1, **payload},
    )
    assert result.status_code == 422


def test_active_or_unknown_run_cannot_be_reviewed(admin, project, db_session):
    rule = _rule(admin, project)
    run = _run(db_session, project)
    db_session.execute(
        text("UPDATE entity_resolution_runs SET status='running' WHERE id=:id"), {"id": run}
    )
    db_session.commit()
    for identifier in (run, uuid.uuid4()):
        result = admin.post(
            f"{_base(project)}/rules/{rule['id']}/resolution-inputs",
            json={"expected_version": 1, "run_id": str(identifier)},
        )
        assert result.status_code == 409, result.text
        db_session.rollback()


def test_review_routes_require_access_capability(user_client, project):
    user_client.headers["X-Tenant-ID"] = str(project.tenant_id)
    base = f"{_base(project)}/rules/{uuid.uuid4()}/resolution-inputs"
    assert user_client.get(base).status_code == 403
    assert (
        user_client.get(f"{_base(project)}/resolution-sources?source_kind=claims").status_code
        == 403
    )
    assert (
        user_client.post(
            base, json={"expected_version": 1, "run_id": str(uuid.uuid4())}
        ).status_code
        == 403
    )


def test_table_review_uses_named_exact_source_and_existing_job_controls(admin, project, db_session):
    import pandas as pd

    from backend.core.tables.transactions import commit_snapshot
    from backend.models.tables.data_tables import DataTable
    from backend.tests.support.database_roles import owner_role

    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Review table",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "department", "type": "TEXT"}],
    )
    db_session.add(table)
    db_session.commit()
    table_id = table.id
    with owner_role(db_session):
        commit_snapshot(
            db_session,
            datatable_id=table_id,
            df=pd.DataFrame({"department": ["Quality"]}),
            schema_snapshot=table.columns,
            idempotency_key=f"review-source-{uuid.uuid4()}",
        )
        db_session.commit()
    dimension = _scope_dimension(admin, project)
    rule = admin.post(
        f"{_base(project)}/rules",
        json={
            "name": "Raw data rule",
            "definition": {
                "kind": "classification",
                "target": "table_rows",
                "table_id": str(table_id),
                "selector": {"asset_kinds": ["datatable"]},
                "scopes": [
                    {
                        "dimension_id": dimension["id"],
                        "values": {"source": "field", "path": ["department"]},
                    }
                ],
            },
        },
    )
    assert rule.status_code == 201, rule.text
    base = f"{_base(project)}/rules/{rule.json()['id']}"
    sources = admin.get(f"{base}/table-input-sources")
    assert sources.status_code == 200, sources.text
    assert [(row["id"], row["name"]) for row in sources.json()["sources"]] == [
        (str(table_id), "Review table")
    ]
    queued = admin.post(
        f"{base}/inputs",
        json={
            "expected_version": 1,
            "source_kind": "table_rows",
            "table_id": str(table_id),
            "expected_transaction_id": sources.json()["sources"][0]["live_transaction_id"],
        },
    )
    assert queued.status_code == 200, queued.text
    job_id = queued.json()["job_id"]
    job = admin.get(f"{_base(project)}/jobs/{job_id}")
    assert job.status_code == 200 and job.json()["status"] == "queued"
    assert admin.post(f"{_base(project)}/jobs/{job_id}/cancel").status_code == 202
    assert admin.get(f"{_base(project)}/jobs/{job_id}").json()["status"] == "cancelled"
