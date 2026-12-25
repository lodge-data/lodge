"""Approving a change approves what its data-reading rules read.

A linked-record grant ("coaches see who they manage") gives nobody keys until a
person approves its inputs. These tests pin that one-click approval covers the
records as they are today and the mapping that produces the relationship, that
the setup and the live check say when a grant has no approved input, and that a
rule saved without approval is fixed, and reverted, through a change set.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.api.admin_access.setup_schemas import AccessSetup
from backend.api.admin_access.who_sees_what_schemas import PersonSpotCheck, RecordSpotCheck
from backend.models.access.change_sets import AccessChangeSet
from backend.models.assets.materializations import AssetMaterialization
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.permissions.access_changes import operations as ops
from backend.modules.permissions.access_changes import spot_checks
from backend.modules.permissions.access_changes.apply import ChangeSetError
from backend.modules.permissions.access_changes.input_sources import NO_APPROVED_INPUT
from backend.modules.permissions.access_changes.setup_document import setup_document
from backend.tests.integration.access.test_access_change_sets import (
    _decide,
    _draft,
    _live,
    _operations,
    _preview,
)
from backend.tests.integration.access.test_access_change_sets import (
    world as world,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.wire_shape import assert_wire_unchanged

pytestmark = pytest.mark.integration

COACH_RULE = "Coaches see who they manage"


def _roster_mapping(owner_engine, f: AccessFixture) -> tuple[uuid.UUID, uuid.UUID]:
    """An active mapping whose relationship mapping writes "manages", with one revision."""
    with Session(owner_engine) as session:
        table = DataTable(
            project_id=f.project,
            tenant_id=f.tenant,
            display_name="Roster",
            pg_table_name=f"roster_{uuid.uuid4().hex}",
        )
        session.add(table)
        session.flush()
        transaction = DataTableTransaction(
            datatable_id=table.id,
            tenant_id=f.tenant,
            transaction_type="snapshot",
            parquet_object_key="test/roster.parquet",
            idempotency_key=uuid.uuid4().hex,
            committed_at=utcnow(),
            committed_by=uuid.UUID(f.principal.principal_id),
        )
        session.add(transaction)
        session.flush()
        mapping = TabularOntologyMapping(
            project_id=f.project,
            tenant_id=f.tenant,
            datatable_id=table.id,
            name="Roster",
            status="active",
            schema_fingerprint="b" * 64,
            mapping_config={
                "entity_type": "coach",
                "relationship_mappings": [
                    {"relationship_type": "manages", "source_column": "athlete_id"}
                ],
            },
        )
        materialization = AssetMaterialization(
            project_id=f.project,
            tenant_id=f.tenant,
            asset_kind="datatable",
            asset_id=table.id,
            metadata_json={"transaction_id": str(transaction.id)},
        )
        session.add_all([mapping, materialization])
        session.commit()
        return mapping.id, materialization.id


def _rule_id(owner_engine, f: AccessFixture, name: str) -> uuid.UUID:
    with Session(owner_engine) as session:
        return session.execute(
            text("SELECT id FROM access_rules WHERE project_id = :p AND name = :n"),
            {"p": f.project, "n": name},
        ).scalar_one()


def _approvals(owner_engine, rule_id: uuid.UUID) -> list[dict]:
    with Session(owner_engine) as session:
        return [
            dict(row)
            for row in session.execute(
                text(
                    "SELECT id, source_kind, mapping_id, materialization_id, completed_at, "
                    "revoked_at FROM access_input_approvals WHERE rule_id = :r "
                    "ORDER BY created_at, id"
                ),
                {"r": rule_id},
            ).mappings()
        ]


def _input_state(owner_engine, f: AccessFixture, rule_id: uuid.UUID) -> dict:
    with Session(owner_engine) as session:
        document = setup_document(session, session.get(Project, f.project))
    assert_wire_unchanged(AccessSetup, document)
    return next(rule for rule in document["rules"] if rule["id"] == str(rule_id))["input_approval"]


def _theo_sees(owner_engine, f: AccessFixture, ids: dict) -> list[str]:
    person = _live(
        owner_engine, f, {"view": "person", "principal_kind": "user", "principal_id": ids["theo"]}
    )
    return [record["id"] for record in person["records"] if record["can_open"]]


def _approve(engine, owner_engine, f: AccessFixture, operations, title: str) -> uuid.UUID:
    change_id, _ = _draft(engine, f, operations, title=title)
    _preview(owner_engine, f, change_id)
    _decide(engine, owner_engine, f, change_id, "approve")
    return change_id


def test_approval_covers_existing_records_and_the_mapping_that_links_them(owner_engine, world):
    f, ids, engine = world
    mapping_id, materialization_id = _roster_mapping(owner_engine, f)
    change_id, _ = _draft(engine, f, _operations(f, ids, uuid.uuid4()))

    preview = _preview(owner_engine, f, change_id)

    [coach_inputs] = [entry for entry in preview["inputs"] if entry["name"] == COACH_RULE]
    assert [source["mapping_id"] for source in coach_inputs["sources"]] == [str(mapping_id)]
    assert coach_inputs["message"] == (
        f"Approving also approves the records “{COACH_RULE}” reads today, and the mapping "
        "“Roster” that links them. That covers every later sync of the mapping until "
        "someone changes it, so approve only if you trust everyone who edits its table."
    )

    _decide(engine, owner_engine, f, change_id, "approve")

    rule_id = _rule_id(owner_engine, f, COACH_RULE)
    approvals = _approvals(owner_engine, rule_id)
    by_kind = {approval["source_kind"]: approval for approval in approvals}
    assert len(approvals) == 2 and set(by_kind) == {"existing", "mapping"}
    assert by_kind["mapping"]["mapping_id"] == mapping_id
    assert by_kind["mapping"]["materialization_id"] == materialization_id
    assert all(approval["completed_at"] is not None for approval in approvals)
    state = _input_state(owner_engine, f, rule_id)
    assert state["state"] == "approved"
    assert [source["name"] for source in state["sources"]] == ["Roster"]
    assert _theo_sees(owner_engine, f, ids) == [ids["athletes"][0]]


def test_a_grant_without_approved_input_is_flagged_and_fixed_by_a_change(owner_engine, world):
    f, ids, engine = world
    _approve(engine, owner_engine, f, _operations(f, ids, uuid.uuid4()), "Coach access")
    rule_id = _rule_id(owner_engine, f, COACH_RULE)
    approvals = tuple(approval["id"] for approval in _approvals(owner_engine, rule_id))

    # Withdraw the approval, as if the rule had been saved without one.
    withdraw = [ops.RevokeRuleInputs(rule_id=rule_id, approval_ids=approvals)]
    _approve(engine, owner_engine, f, withdraw, "Withdraw coach inputs")

    assert _input_state(owner_engine, f, rule_id)["state"] == "missing"
    assert _theo_sees(owner_engine, f, ids) == []
    summary = _live(owner_engine, f, {"view": "summary"})
    [warning] = [item for item in summary["warnings"] if item["rule"] == str(rule_id)]
    assert warning["reason"] == NO_APPROVED_INPUT
    expected = f"The rule “{COACH_RULE}” gives nobody access: {NO_APPROVED_INPUT}."
    assert warning["message"] == expected

    approve = [ops.ApproveRuleInputs(rule_id=rule_id)]
    change_id, _ = _draft(engine, f, approve, title="Approve coach inputs")
    preview = _preview(owner_engine, f, change_id)
    assert [rule["change"] for rule in preview["rules"]] == ["inputs_approved"]
    assert preview["rules"][0]["people_given_access"] == 1
    theo = next(person for person in preview["people"] if person["ref"] == f"user:{ids['theo']}")
    assert [group["after"] for group in theo["groups"].values() if group["total"] == 3] == [1]

    _decide(engine, owner_engine, f, change_id, "approve")

    assert _input_state(owner_engine, f, rule_id)["state"] == "approved"
    assert _theo_sees(owner_engine, f, ids) == [ids["athletes"][0]]
    summary = _live(owner_engine, f, {"view": "summary"})
    assert not [item for item in summary["warnings"] if item["rule"] == str(rule_id)]

    _decide(engine, owner_engine, f, change_id, "revert")

    assert _input_state(owner_engine, f, rule_id)["state"] == "missing"
    assert _theo_sees(owner_engine, f, ids) == []


def test_approving_inputs_of_a_rule_that_reads_no_records_is_refused(owner_engine, world):
    f, ids, engine = world
    _approve(engine, owner_engine, f, _operations(f, ids, uuid.uuid4()), "Coach access")
    viewers = _rule_id(owner_engine, f, "Viewers see everyone")

    with pytest.raises(ChangeSetError, match="reads no record content to approve") as refused:
        _draft(engine, f, [ops.ApproveRuleInputs(rule_id=viewers)], title="Nothing to approve")
    assert refused.value.index == 0


def test_spot_checks_say_what_the_change_does_to_one_person_and_one_record(owner_engine, world):
    f, ids, engine = world
    change_id, _ = _draft(engine, f, _operations(f, ids, uuid.uuid4()))
    _preview(owner_engine, f, change_id)

    with Session(owner_engine) as session:
        job_id = session.get(AccessChangeSet, change_id).preview_job_id
        index = spot_checks.load_preview(session, f.project, job_id)
    person = spot_checks.person_check(index, f"user:{ids['theo']}", limit=100, offset=0)
    assert [line["change"] for line in person["records"]] == ["loses", "loses", None]
    assert_wire_unchanged(PersonSpotCheck, person)
    record = spot_checks.record_check(index, ids["athletes"][1])
    assert record["record"]["id"] == ids["athletes"][1]
    assert_wire_unchanged(RecordSpotCheck, record)
