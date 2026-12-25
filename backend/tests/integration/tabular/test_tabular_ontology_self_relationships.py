"""Self-referential and version-resilient relationship target resolution.

Two failure modes pinned here:
- Self-referential mappings (org charts: staff.reports_to -> staff) could
  never bootstrap: the target precheck demanded pre-existing contributions
  from the ACTIVE target mapping, which for a self-reference is the very
  mapping being materialized. Targets now resolve from the run's own
  entities, with a post-pass for forward references.
- Version staleness: target resolution was scoped to the active target
  mapping VERSION's contributions, so superseding a target mapping (new
  version not yet materialized) silently broke every mapping pointing at
  its table. Resolution is now datatable-scoped: identity columns are
  validated to match across versions, so any version's entities count.
"""

# ruff: noqa: F403,F405

from __future__ import annotations

import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


def _org_edges(db_session: Session, project: Project) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for edge in db_session.scalars(
        select(EntityRelationship).where(
            col(EntityRelationship.project_id) == project.id,
            col(EntityRelationship.relationship_type) == "reports_to",
        )
    ):
        from_entity = db_session.get(Entity, edge.from_entity_id)
        to_entity = db_session.get(Entity, edge.to_entity_id)
        pairs.add((from_entity.canonical_name, to_entity.canonical_name))
    return pairs


def test_self_referential_relationship_materializes_in_one_run(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Org chart in a single pass, including the forward reference: the
    report's row comes BEFORE the manager's row, so the edge can only
    exist if the deferred post-pass resolves it."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["staff"],
        relationship_types=[("reports_to", "staff", "staff")],
    )
    staff_table = _datatable(
        db_session,
        project,
        name="Staff",
        columns=_columns("staff_id", "name", "reports_to"),
        pk_columns=["staff_id"],
        row_count=3,
    )
    staff_mapping = _mapping(
        db_session,
        staff_table,
        entity_type="staff",
        identity_columns=["staff_id"],
        name_column="name",
        relationship_mappings=[
            {
                "relationship_type": "reports_to",
                "source_columns": ["reports_to"],
                "target_datatable_id": str(staff_table.id),
                "target_identity_columns": ["staff_id"],
                "target_entity_type": "staff",
            }
        ],
    )
    _patch_rows(
        monkeypatch,
        {
            staff_table.id: [
                # Forward reference: S002 reports to S001, whose row is later.
                {"staff_id": "S002", "name": "Rose Okafor", "reports_to": "S001"},
                {"staff_id": "S001", "name": "Meredith Kolb", "reports_to": ""},
                # Backward reference: S003's manager row already processed.
                {"staff_id": "S003", "name": "Curt Vandermeer", "reports_to": "S001"},
            ]
        },
    )
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 1)

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=staff_mapping,
        datatable=staff_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert run.status == "completed", run.failures
    assert run.entity_count == 3
    assert _org_edges(db_session, project) == {
        ("Rose Okafor", "Meredith Kolb"),
        ("Curt Vandermeer", "Meredith Kolb"),
    }

    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=staff_mapping,
        datatable=staff_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert rerun.status == "completed"
    assert _org_edges(db_session, project) == {
        ("Rose Okafor", "Meredith Kolb"),
        ("Curt Vandermeer", "Meredith Kolb"),
    }


def test_relationship_targets_survive_target_mapping_supersede(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new (unmaterialized) version of the target mapping must not break
    mappings that point at its table: the entities materialized by the
    superseded version are the same entities."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account", "contact"],
        relationship_types=[("contact_at_account", "contact", "account")],
    )
    account_table = _datatable(
        db_session,
        project,
        name="Accounts SS",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    account_mapping_v1 = _mapping(
        db_session,
        account_table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    contact_table = _datatable(
        db_session,
        project,
        name="Contacts SS",
        columns=_columns("contact_id", "account_id", "full_name"),
        pk_columns=["contact_id"],
        row_count=1,
    )
    contact_mapping = _mapping(
        db_session,
        contact_table,
        entity_type="contact",
        identity_columns=["contact_id"],
        name_column="full_name",
        relationship_mappings=[
            {
                "relationship_type": "contact_at_account",
                "source_columns": ["account_id"],
                "target_datatable_id": str(account_table.id),
                "target_identity_columns": ["account_id"],
                "target_entity_type": "account",
            }
        ],
    )
    _patch_rows(
        monkeypatch,
        {
            account_table.id: [{"account_id": "acct-1", "account_name": "Acme"}],
            contact_table.id: [
                {"contact_id": "contact-1", "account_id": "acct-1", "full_name": "Ada"}
            ],
        },
    )
    account_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=account_mapping_v1,
        datatable=account_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert account_run.status == "completed"

    # Supersede the accounts mapping with a new, never-materialized version.
    account_mapping_v1.status = "superseded"
    db_session.add(account_mapping_v1)
    _mapping(
        db_session,
        account_table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
        version=2,
    )
    db_session.commit()

    contact_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=contact_mapping,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert contact_run.status == "completed", contact_run.failures
    assert contact_run.relationship_count == 1
    edges = list(
        db_session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.project_id) == project.id,
                col(EntityRelationship.relationship_type) == "contact_at_account",
            )
        )
    )
    assert len(edges) == 1


def test_relationship_still_blocks_on_never_materialized_target_table(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Datatable-scoped resolution loosens the version pin, not the
    guarantee: a target TABLE with no materialized entities from any
    mapping version still fails the run instead of silently producing
    zero edges."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account", "contact"],
        relationship_types=[("contact_at_account", "contact", "account")],
    )
    account_table = _datatable(
        db_session,
        project,
        name="Accounts NM",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    _mapping(
        db_session,
        account_table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    contact_table = _datatable(
        db_session,
        project,
        name="Contacts NM",
        columns=_columns("contact_id", "account_id", "full_name"),
        pk_columns=["contact_id"],
        row_count=1,
    )
    contact_mapping = _mapping(
        db_session,
        contact_table,
        entity_type="contact",
        identity_columns=["contact_id"],
        name_column="full_name",
        relationship_mappings=[
            {
                "relationship_type": "contact_at_account",
                "source_columns": ["account_id"],
                "target_datatable_id": str(account_table.id),
                "target_identity_columns": ["account_id"],
                "target_entity_type": "account",
            }
        ],
    )
    _patch_rows(
        monkeypatch,
        {
            account_table.id: [{"account_id": "acct-1", "account_name": "Acme"}],
            contact_table.id: [
                {"contact_id": "contact-1", "account_id": "acct-1", "full_name": "Ada"}
            ],
        },
    )
    blocked = materialize_tabular_ontology_mapping(
        db_session,
        mapping=contact_mapping,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert blocked.status == "failed"
    assert "must materialize entities" in blocked.failures[0]["error"]


def test_target_resolution_scoped_to_entity_type_on_shared_table(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One table can feed several active mappings with different entity
    types. Another type's contributions must neither satisfy the
    precheck nor supply relationship endpoints."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["recruit", "college", "contact"],
        relationship_types=[("contact_for_recruit", "contact", "recruit")],
    )
    shared_table = _datatable(
        db_session,
        project,
        name="Recruit Feed",
        columns=_columns("id", "label"),
        pk_columns=["id"],
        row_count=1,
    )
    recruit_mapping = _mapping(
        db_session,
        shared_table,
        entity_type="recruit",
        identity_columns=["id"],
        name_column="label",
    )
    college_mapping = _mapping(
        db_session,
        shared_table,
        entity_type="college",
        identity_columns=["id"],
        name_column="label",
        version=2,
    )
    contact_table = _datatable(
        db_session,
        project,
        name="Recruit Contacts",
        columns=_columns("contact_id", "recruit_id", "full_name"),
        pk_columns=["contact_id"],
        row_count=1,
    )
    contact_mapping = _mapping(
        db_session,
        contact_table,
        entity_type="contact",
        identity_columns=["contact_id"],
        name_column="full_name",
        relationship_mappings=[
            {
                "relationship_type": "contact_for_recruit",
                "source_columns": ["recruit_id"],
                "target_mapping_id": str(recruit_mapping.id),
                "target_identity_columns": ["id"],
                "target_entity_type": "recruit",
            }
        ],
    )
    _patch_rows(
        monkeypatch,
        {
            shared_table.id: [{"id": "r-1", "label": "Prospect One"}],
            contact_table.id: [{"contact_id": "c-1", "recruit_id": "r-1", "full_name": "Ada"}],
        },
    )
    # Only the COLLEGE mapping has materialized. Its contributions share
    # the table (and the row_key, same identity column) but are the
    # wrong entity type - the contact run must fail closed.
    college_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=college_mapping,
        datatable=shared_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert college_run.status == "completed"
    blocked = materialize_tabular_ontology_mapping(
        db_session,
        mapping=contact_mapping,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert blocked.status == "failed"
    assert "must materialize entities" in blocked.failures[0]["error"]

    # After the recruit mapping materializes, the edge must bind to the
    # RECRUIT entity even though a college entity shares the row_key.
    recruit_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=recruit_mapping,
        datatable=shared_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert recruit_run.status == "completed"
    contact_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=contact_mapping,
        datatable=contact_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert contact_run.status == "completed", contact_run.failures
    edge = db_session.scalars(
        select(EntityRelationship).where(
            col(EntityRelationship.project_id) == project.id,
            col(EntityRelationship.relationship_type) == "contact_for_recruit",
        )
    ).one()
    target = db_session.get(Entity, edge.to_entity_id)
    assert target.entity_type == "recruit"
