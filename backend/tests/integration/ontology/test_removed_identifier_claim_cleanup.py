"""Complete observation retires removed claims without losing current evidence."""

import uuid
from unittest.mock import Mock

import pytest
from sqlalchemy import text

from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.modules.ontology.tabular_mapping.identifiers.observation_cleanup import (
    revoke_unobserved_identifier_claims,
)
from backend.modules.ontology.tabular_mapping.identifiers.run_dedup import (
    prepare_materialization_identifier_claims,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import (
    RunScratch,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.tests.support.owner_privileges import detach_claim_tenant
from backend.tests.unit.apps.test_stage26_bounded_cleanup import _run
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import (
    source_entity,
    source_mapping,
)

pytestmark = pytest.mark.integration


def _fixture(session, project, *, scratch=True):
    table, mapping = source_mapping(session, project, entity_type="thing", identity_columns=["id"])
    run = _run(session, project, table.id, mapping.id)
    ledger = RunScratch(session, run_id=run.id) if scratch else None
    rows = MaterializedRows(scratch=ledger)
    ns = IdentityNamespace(name="removed_" + uuid.uuid4().hex, display_name="Removed")
    session.add(ns)
    session.flush()
    records = []
    id_base = uuid.uuid4().int & ~((1 << 32) - 1)
    for index, key in enumerate(
        [
            "seen",
            "seen",
            "removed",
            "removed",
            "manual",
            "other_mapping",
            "other_source",
            "unlocated",
        ]
    ):
        entity = source_entity(
            project, table_id=table.id, name=key, identity={"id": key}, entity_type="thing"
        )
        session.add(entity)
        session.flush()
        claim = EntityIdentifierClaim(
            id=uuid.UUID(int=id_base + index),
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="thing",
            namespace_id=ns.id,
            namespace_name=ns.name,
            raw_value=str(index),
            normalized_value=str(index),
            source_asset_kind="datatable",
            source_asset_id=uuid.uuid4() if key == "other_source" else table.id,
            source_locator={} if key == "unlocated" else {"row_key": key},
            metadata_json={
                "mapping_id": str(uuid.uuid4() if key == "other_mapping" else mapping.id),
                "source": "manual" if key == "manual" else "tabular_mapping.identity_resolution",
                "source_column": "id",
            },
        )
        session.add(claim)
        records.append(claim)
    session.commit()
    for record in records:
        session.refresh(record)
    rows.pending_reused_identifier_claim_values = [
        {**r.model_dump(), "id": uuid.uuid4()} for r in records[:2]
    ]
    prepare_materialization_identifier_claims(session, rows)
    if ledger:
        old = MaterializedRows(scratch=RunScratch(session, run_id=run.id, generation=uuid.uuid4()))
        old.pending_reused_identifier_claim_values = [r.model_dump() for r in records[2:]]
        prepare_materialization_identifier_claims(session, old)
    session.flush()
    return mapping, rows, records


@pytest.mark.parametrize("scratch", [False, True])
def test_full_cleanup_repairs_orphans_and_is_retry_idempotent(db_session, project, scratch):
    mapping, rows, records = _fixture(db_session, project, scratch=scratch)
    before = dict(
        db_session.execute(
            text("SELECT id, ctid::text FROM entity_identifier_claims WHERE project_id=:project"),
            {"project": project.id},
        ).all()
    )
    checkpoint = Mock()
    progress = Mock()
    assert (
        revoke_unobserved_identifier_claims(
            db_session,
            mapping=mapping,
            rows=rows,
            checkpoint=checkpoint,
            page_size=2,
            progress_callback=progress,
        )
        == 3
    )
    assert checkpoint.call_count == 4  # Three checked pages and final empty probe.
    assert [call.args[1] for call in progress.call_args_list] == [0, 2, 4, 5]
    db_session.expire_all()
    assert [r.revoked_at is not None for r in records] == [
        False,
        False,
        True,
        True,
        False,
        False,
        False,
        True,
    ]
    after = dict(
        db_session.execute(
            text("SELECT id, ctid::text FROM entity_identifier_claims WHERE project_id=:project"),
            {"project": project.id},
        ).all()
    )
    assert all(before[r.id] == after[r.id] for r in records if r.revoked_at is None)
    assert (
        revoke_unobserved_identifier_claims(db_session, mapping=mapping, rows=rows, page_size=2)
        == 0
    )


def test_failed_rows_prevent_full_claim_retirement(db_session, project):
    mapping, rows, records = _fixture(db_session, project)
    rows.failure_count = 1
    assert revoke_unobserved_identifier_claims(db_session, mapping=mapping, rows=rows) == 0
    db_session.expire_all()
    assert all(r.revoked_at is None for r in records)


def test_cancellation_stops_before_next_claim_page(db_session, project):
    mapping, rows, records = _fixture(db_session, project)

    def cancelled():
        raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        revoke_unobserved_identifier_claims(
            db_session, mapping=mapping, rows=rows, checkpoint=cancelled, page_size=2
        )
    assert all(r.revoked_at is None for r in records)


@pytest.mark.parametrize("field", ["tenant_id", "project_id", "project_branch_id"])
def test_other_scopes_are_not_retired(db_session, project, field):
    from backend.core.ontology.branch_scope import project_branch_scope
    from backend.models.projects.projects import Project
    from backend.tests.unit.branches.test_branch_purge_batching import _branch

    mapping, rows, records = _fixture(db_session, project)
    claim = records[2]
    if field == "tenant_id":
        detach_claim_tenant(db_session, claim)
    elif field == "project_id":
        other = Project(
            name="Other claim scope", owner_id=project.owner_id, tenant_id=project.tenant_id
        )
        db_session.add(other)
        db_session.flush()
        claim.project_id = other.id
    else:
        branch = _branch(db_session, project)
        with project_branch_scope(branch.id):
            claim.project_branch_id = branch.id
            db_session.add(claim)
            db_session.flush()
    db_session.add(claim)
    db_session.flush()
    assert revoke_unobserved_identifier_claims(db_session, mapping=mapping, rows=rows) == 2
    db_session.expire_all()
    with project_branch_scope(branch.id if field == "project_branch_id" else None):
        assert claim.revoked_at is None


def test_checkpointed_revoke_resumes_without_rewriting_survivors(db_session, project):
    mapping, rows, records = _fixture(db_session, project)
    calls = 0

    def checkpoint():
        nonlocal calls
        db_session.commit()
        calls += 1
        if calls == 3:
            raise RuntimeError("worker interrupted")

    with pytest.raises(RuntimeError, match="worker interrupted"):
        revoke_unobserved_identifier_claims(
            db_session, mapping=mapping, rows=rows, checkpoint=checkpoint, page_size=2
        )
    db_session.expire_all()
    assert records[2].revoked_at is not None and records[3].revoked_at is not None
    assert (
        revoke_unobserved_identifier_claims(db_session, mapping=mapping, rows=rows, page_size=2)
        == 1
    )


@pytest.mark.parametrize("tenantless", [False, True])
def test_selected_branch_and_null_tenant(db_session, project, tenantless):
    from backend.core.ontology.branch_scope import project_branch_scope
    from backend.tests.unit.branches.test_branch_purge_batching import _branch

    if tenantless:
        project.tenant_id = None
        db_session.add(project)
        db_session.flush()
    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        mapping, rows, records = _fixture(db_session, project)
        assert revoke_unobserved_identifier_claims(db_session, mapping=mapping, rows=rows) == 3
        db_session.expire_all()
        assert [r.revoked_at is not None for r in records] == [
            False,
            False,
            True,
            True,
            False,
            False,
            False,
            True,
        ]


def test_full_replay_retires_changed_or_removed_nonidentity_identifiers(
    db_session,
    project,
    monkeypatch,
):
    from backend.tests.integration.tabular.test_tabular_materialization_identifier_claim_reruns import (  # noqa: E501
        _claims,
        _materialize,
    )
    from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
        _columns,
        _datatable,
        _mapping,
        _patch_rows,
        _seed_entity_type,
    )

    _seed_entity_type(db_session, project, "account")
    table = _datatable(
        db_session,
        project,
        name="External IDs",
        columns=_columns("account_id", "account_name", "region", "tier", "external_id"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        property_provenance_mode="row",
        emit_identifier_claims=True,
        extra_property_mappings=[
            {"column": "external_id", "property": "external_id", "type": "string"}
        ],
    )
    config = {
        **mapping.mapping_config,
        "identity_resolution": {
            "identifier_claims": [
                {"namespace": "openalex_work_id", "column": "account_id", "role": "entity_unique"},
                {"namespace": "openalex_work_id", "column": "external_id", "role": "entity_unique"},
            ]
        },
    }
    mapping.mapping_config = config
    db_session.add(mapping)
    db_session.commit()
    row = {
        "account_id": "https://openalex.org/W1",
        "account_name": "Stable",
        "region": "NA",
        "tier": "g",
    }
    stable_id = None
    for external, expected in [
        ("https://openalex.org/W10", {"W1", "W10"}),
        ("https://openalex.org/W11", {"W1", "W11"}),
        (None, {"W1"}),
    ]:
        _patch_rows(monkeypatch, {table.id: [{**row, "external_id": external}]})
        _materialize(db_session, project, mapping, table)
        claims = _claims(db_session, project)
        assert {c.normalized_value for c in claims if c.revoked_at is None} == expected
        primary = next(c for c in claims if c.normalized_value == "W1")
        stable_id = stable_id or primary.entity_id
        assert primary.entity_id == stable_id
    mapping.mapping_config = {**config, "identity_resolution": {"enabled": False}}
    db_session.add(mapping)
    db_session.commit()
    _materialize(db_session, project, mapping, table)
    assert all(c.revoked_at is not None for c in _claims(db_session, project))


def test_missing_claim_in_reused_entity_is_restored(db_session, project):
    from sqlmodel import col, select

    from backend.models.base import utcnow
    from backend.modules.ontology.tabular_mapping.materialization import inserts

    mapping, rows, records = _fixture(db_session, project)
    prior = records[0]
    prior.revoked_at = utcnow()
    db_session.add(prior)
    db_session.flush()
    value = {**prior.model_dump(), "id": uuid.uuid4(), "revoked_at": None}
    replay = MaterializedRows(
        scratch=rows.scratch,
        identifier_claim_count=1,
        pending_reused_identifier_claim_values=[value],
    )
    inserts.persist_materialized_row_inserts(db_session, replay)
    active = list(
        db_session.scalars(
            select(EntityIdentifierClaim).where(
                col(EntityIdentifierClaim.entity_id) == prior.entity_id,
                col(EntityIdentifierClaim.revoked_at).is_(None),
            )
        )
    )
    assert len(active) == 1 and active[0].id == value["id"]
    assert replay.identifier_claim_count == 1


def test_without_scratch_changed_claim_observes_actual_id(db_session, project):
    from backend.modules.ontology.tabular_mapping.identifiers.persistence import (
        persist_materialization_identifier_claims,
    )

    mapping, rows, records = _fixture(db_session, project, scratch=False)
    prior = records[0]
    value = {**prior.model_dump(), "id": uuid.uuid4(), "confidence": 0.75}
    rows.observed_identifier_claim_ids.clear()
    rows.pending_identifier_claim_values = [value]
    rows.identifier_claim_count = 1
    persist_materialization_identifier_claims(db_session, rows)
    assert rows.observed_identifier_claim_ids == {prior.id}
    assert rows.identifier_claim_count == 1
    revoke_unobserved_identifier_claims(db_session, mapping=mapping, rows=rows)
    db_session.expire_all()
    assert prior.revoked_at is None
    assert prior.confidence == 0.75
