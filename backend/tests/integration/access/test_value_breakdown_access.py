"""A derived value's breakdown counts only what the viewer may read.

Four invoices feed one total. One invoice is readable only with the ``staff``
key, and another's amount is a protected value only ``staff`` may see. A member
without the key sees the hidden invoice as a count and nothing else, and totals
that leave out both the hidden invoice and the protected amount, so neither can
be inferred.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.lineage.value_breakdown_models import BreakdownRequest
from backend.modules.lineage.value_breakdown_service import answer_breakdown
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    restrict_entity,
)

pytestmark = pytest.mark.integration

HIDDEN_NAME = "Staff only invoice sentinel"
PROTECTED_AMOUNT = 987654


@dataclass
class Invoices:
    keys: AthleteKeys
    ids: list[uuid.UUID]
    athletes: dict[str, uuid.UUID]


def _entity(
    session: Session, project: Project, entity_type: str, name: str, **properties: object
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties=properties,
        mention_count=1,
    )
    session.add(entity)
    session.flush()
    return entity


@pytest.fixture
def invoices(db_session: Session, project: Project) -> Invoices:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="invoice",
            display_name="Invoice",
            stratum="operational",
            operational_config={
                "states": [
                    {"name": "open", "display_name": "Open"},
                    {"name": "paid", "display_name": "Paid"},
                ],
                "initial_state": "open",
            },
        )
    )
    athletes = {
        name: _entity(db_session, project, "person", name).id
        for name in ("Colby Winslow", "Ava Ortiz")
    }
    rows = [
        ("Colby Winslow / installment 1", 1200, "Colby Winslow"),
        ("Colby Winslow / installment 2", 800, "Colby Winslow"),
        ("Ava Ortiz / installment 1", PROTECTED_AMOUNT, "Ava Ortiz"),
        (HIDDEN_NAME, 5000, "Ava Ortiz"),
    ]
    entities = []
    for name, amount, athlete in rows:
        invoice = _entity(
            db_session, project, "invoice", name, amount=amount, due_date="2026-08-30"
        )
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=invoice.id,
                to_entity_id=athletes[athlete],
                relationship_type="invoice_athlete",
            )
        )
        entities.append(invoice)
    db_session.flush()
    ids = [entity.id for entity in entities]
    keys = define_dimension(db_session, project, "finance", ["staff"])
    _protect_property(db_session, keys, entities[2], "amount", "staff")
    restrict_entity(db_session, keys, ids[3], "staff")
    db_session.commit()
    return Invoices(keys=keys, ids=ids, athletes=athletes)


def _body(invoices: Invoices, **extra: object) -> BreakdownRequest:
    return BreakdownRequest.model_validate(
        {
            "refs": [
                {"entity_id": str(entity_id), "property_names": ["amount", "due_date"]}
                for entity_id in invoices.ids
            ],
            **extra,
        }
    )


def _answer(session: Session, project: Project, body: BreakdownRequest):
    return answer_breakdown(
        session, body, home_project=project.id, readable=lambda candidate: candidate == project.id
    ).response


def test_a_member_without_the_key_sees_hidden_inputs_only_as_a_count(
    db_session: Session, project: Project, member: User, invoices: Invoices
) -> None:
    with _as(project, member):
        response = _answer(db_session, project, _body(invoices))

    assert (response.contributors.shown, response.contributors.hidden) == (3, 1)
    assert response.measure is not None
    assert (response.measure.total, response.measure.counted, response.measure.withheld) == (
        2000.0,
        2,
        1,
    )
    athlete = next(d for d in response.dimensions if d.id == "rel:invoice_athlete")
    assert [(g.label, g.count, g.total) for g in athlete.groups] == [
        ("Colby Winslow", 2, 2000.0),
        ("Ava Ortiz", 1, 0.0),
    ]
    text = response.model_dump_json()
    assert HIDDEN_NAME not in text
    assert str(invoices.ids[3]) not in text
    assert str(PROTECTED_AMOUNT) not in text


def test_a_member_with_the_key_sees_every_input(
    db_session: Session, project: Project, member: User, invoices: Invoices
) -> None:
    with _as(project, member) as principal:
        grant_principal(db_session, invoices.keys, principal, "staff")
        response = _answer(db_session, project, _body(invoices))

    assert (response.contributors.shown, response.contributors.hidden) == (4, 0)
    assert response.measure is not None
    assert response.measure.total == 2000.0 + PROTECTED_AMOUNT + 5000
    first = response.records.items[0]
    assert first.name == "Ava Ortiz / installment 1"  # largest amount first
    assert first.values["state"] == "Open"


def test_the_drill_path_and_records_follow_the_linked_record(
    db_session: Session, project: Project, member: User, invoices: Invoices
) -> None:
    colby = str(invoices.athletes["Colby Winslow"])
    with _as(project, member):
        response = _answer(
            db_session,
            project,
            _body(invoices, path=[{"dimension": "rel:invoice_athlete", "key": colby}]),
        )

    assert (response.filtered, response.filtered_total) == (2, 2000.0)
    assert [record.measure for record in response.records.items] == [1200.0, 800.0]
    assert response.records.items[0].values["rel:invoice_athlete"] == "Colby Winslow"


def test_the_signed_in_route_answers_for_the_project_and_refuses_bad_paths(
    admin_client: TestClient, project: Project, invoices: Invoices
) -> None:
    url = f"/api/ontology/value-breakdown?project_id={project.id}"
    body = _body(invoices).model_dump(mode="json")

    answered = admin_client.post(url, json=body)
    refused = admin_client.post(url, json={**body, "path": [{"dimension": "bogus", "key": "x"}]})
    unknown = admin_client.post(
        url, json={"refs": [{"entity_id": str(uuid.uuid4()), "property_names": ["amount"]}]}
    )

    assert answered.status_code == 200, answered.text
    # The administrator holds no finance key, so the staff-only invoice is hidden.
    assert answered.json()["contributors"]["shown"] == 3
    assert refused.status_code == 422
    assert unknown.status_code == 200
    assert unknown.json()["contributors"] == {"total": 1, "shown": 0, "hidden": 1, "deleted": 0}
