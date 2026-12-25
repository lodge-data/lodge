"""Tabular ontology materialization integration tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403
from backend.tests.support.branch_worker import branch_worker_scope


def test_materialize_uses_name_template_for_canonical_name(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end: with a name_template, materialized entities have
    canonical_name rendered from the template, not the bare identity
    or name_column. This is the user-visible payoff -- an entity
    called 'John Smith' instead of 'recruit/123'."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["recruit"]
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id", "first_name", "last_name"),
        pk_columns=["id"],
        row_count=2,
    )
    config = {
        "entity_type": "recruit",
        "display_name": "Recruit",
        "identity_columns": ["id"],
        "name_column": None,
        "name_template": "{first_name} {last_name}",
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    proposal = _proposal(db_session, table, config)
    mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {"id": "1", "first_name": "John", "last_name": "Smith"},
                {"id": "2", "first_name": "Jane", "last_name": "Doe"},
            ]
        },
    )
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert run.status == "completed"
    names = sorted(e.canonical_name for e in _entities(db_session, project))
    assert names == ["Jane Doe", "John Smith"]


def test_materialize_template_falls_back_to_identity_when_tokens_blank(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If every template token is empty/null on a row, the rendered
    name would be a bare separator (' ' or empty). Fall back to the
    identity-joined name so the entity always has something usable."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["recruit"]
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id", "first_name", "last_name"),
        pk_columns=["id"],
        row_count=1,
    )
    config = {
        "entity_type": "recruit",
        "display_name": "Recruit",
        "identity_columns": ["id"],
        "name_column": None,
        "name_template": "{first_name} {last_name}",
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    proposal = _proposal(db_session, table, config)
    mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    _patch_rows(
        monkeypatch,
        {table.id: [{"id": "42", "first_name": None, "last_name": None}]},
    )
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert run.status == "completed"
    entity = _entities(db_session, project)[0]
    assert entity.canonical_name == "42"


def test_approval_does_not_supersede_other_entity_types_on_same_table(
    db_session: Session,
    project: Project,
) -> None:
    """Multi-mapping per table: approving a College mapping on a
    Recruits DataTable must NOT supersede the existing Recruit
    mapping. The invariant is "at most one active mapping per
    (datatable, entity_type)" -- without this, every new entity-type
    extraction blows away the others."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["recruit", "college"],
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id", "first_name", "origin_id", "origin_name"),
        pk_columns=["id"],
    )
    recruit_config = {
        "entity_type": "recruit",
        "display_name": "Recruit",
        "identity_columns": ["id"],
        "name_column": "first_name",
        "property_mappings": [],
        "relationship_mappings": [],
        "allow_no_property_mappings": True,
        "schema_fingerprint": schema_fingerprint(table),
    }
    college_config = {
        "entity_type": "college",
        "display_name": "College",
        "identity_columns": ["origin_id"],
        "name_column": "origin_name",
        "property_mappings": [],
        "relationship_mappings": [],
        "allow_no_property_mappings": True,
        "schema_fingerprint": schema_fingerprint(table),
    }
    recruit_proposal = _proposal(db_session, table, recruit_config)
    recruit_mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=recruit_proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    college_proposal = _proposal(db_session, table, college_config)
    college_mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=college_proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    db_session.refresh(recruit_mapping)
    db_session.refresh(college_mapping)
    assert recruit_mapping.status == "active", (
        "Existing Recruit mapping must remain active when a different "
        "entity_type is approved on the same table."
    )
    assert college_mapping.status == "active"


def test_approval_supersedes_same_entity_type_on_same_table(
    db_session: Session,
    project: Project,
) -> None:
    """Same entity_type on the same table is the version-history case:
    the new approval should still supersede the old one. This pins
    the existing behavior so the multi-mapping change doesn't
    accidentally allow two active Recruit mappings to coexist (which
    would make queries/materialization nondeterministic)."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["recruit"]
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id", "first_name"),
        pk_columns=["id"],
    )
    config_v1 = {
        "entity_type": "recruit",
        "display_name": "Recruit v1",
        "identity_columns": ["id"],
        "name_column": "first_name",
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    config_v2 = dict(config_v1, display_name="Recruit v2")
    p1 = _proposal(db_session, table, config_v1)
    m1 = approve_tabular_ontology_proposal(
        db_session,
        proposal=p1,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    p2 = _proposal(db_session, table, config_v2)
    m2 = approve_tabular_ontology_proposal(
        db_session,
        proposal=p2,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    db_session.refresh(m1)
    db_session.refresh(m2)
    assert m1.status == "superseded"
    assert m2.status == "active"


@pytest.mark.usefixtures("acting_admin")
def test_projection_runner_manual_and_event_paths_are_equivalent(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    session_factory,
) -> None:
    """Manual and event-triggered projection converge through one runner."""

    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["account"]
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "name", "region"),
        pk_columns=["account_id"],
        row_count=1,
    )
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {
                    "account_id": "acct-1",
                    "name": "Acme",
                    "region": "West",
                }
            ]
        },
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="name",
        property_mappings=[{"property": "region", "column": "region", "type": "string"}],
    )

    add_partition_key(db_session, TABULAR_ONTOLOGY_PARTITION_SPEC, str(mapping.id))
    event_result = dispatch_single_asset(
        db_session,
        "tabular_ontology",
        partition_key=str(mapping.id),
        include_upstream=False,
        metadata={
            CONTEXT_TRIGGER_KIND: PROJECTION_TRIGGER_EVENT,
            CONTEXT_POLICY_ID: "legacy:immediate",
            CONTEXT_POLICY_MODE: "immediate",
        },
    )
    assert event_result.failed == 0
    assert event_result.succeeded == 1
    with branch_worker_scope(db_session):
        _complete_queued_materialization(
            db_session,
            uuid.UUID(event_result.results["tabular_ontology"]["run_id"]),
            session_factory,
            monkeypatch,
        )

    event_state = _graph_state(db_session, project)
    latest_projection = db_session.scalars(
        select(OntologyProjectionRun)
        .where(col(OntologyProjectionRun.project_id) == project.id)
        .order_by(
            col(OntologyProjectionRun.started_at).desc(), col(OntologyProjectionRun.id).desc()
        )
    ).first()
    assert latest_projection is not None
    assert latest_projection.trigger_kind == PROJECTION_TRIGGER_EVENT
    assert latest_projection.policy_id == "legacy:immediate"
    assert latest_projection.projector_id == tabular_entity_projector_id(mapping.id)
    assert latest_projection.metadata_json["entity_projector_key"] == TABULAR_ENTITY_PROJECTOR_KEY
    # A refresh that writes entities asks for resolution.
    assert latest_projection.stage_statuses["entity_resolution"]["status"] == "completed"
    assert latest_projection.stage_statuses["profile_consolidation"]["status"] == "completed"
    assert latest_projection.stage_statuses["graph_writes"]["status"] == "completed"

    manual_run = run_tabular_mapping_projection(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        trigger_kind=PROJECTION_TRIGGER_MANUAL,
    )
    assert manual_run.status == "completed"
    manual_state = _graph_state(db_session, project)
    assert manual_state == event_state

    scheduled_run = run_tabular_mapping_projection(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        trigger_kind=PROJECTION_TRIGGER_SCHEDULED,
    )
    assert scheduled_run.status == "completed"
    assert _graph_state(db_session, project) == manual_state

    pipeline_run = run_tabular_mapping_projection(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        trigger_kind=PROJECTION_TRIGGER_PIPELINE,
    )
    assert pipeline_run.status == "completed"
    assert _graph_state(db_session, project) == manual_state


def test_a_new_mapping_version_refreshes_the_entities_its_predecessor_made(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mapping a new column is a new mapping version with a new id. Its first
    run must write that column onto every existing entity, not only onto rows
    it creates -- before, v1's entities were skipped as "owned by another
    mapping" and never gained the new property."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["recruit"]
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id", "first_name", "school"),
        pk_columns=["id"],
        row_count=2,
    )
    config_v1 = {
        "entity_type": "recruit",
        "display_name": "Recruit",
        "identity_columns": ["id"],
        "name_column": "first_name",
        "property_mappings": [],
        "allow_no_property_mappings": True,
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    m1 = approve_tabular_ontology_proposal(
        db_session,
        proposal=_proposal(db_session, table, config_v1),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    _patch_rows(monkeypatch, {table.id: [{"id": "1", "first_name": "John", "school": "Ohio"}]})
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=m1,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    [existing] = _entities(db_session, project)
    assert "school" not in (existing.properties or {})

    config_v2 = dict(
        config_v1,
        property_mappings=[{"property": "school", "column": "school", "type": "string"}],
    )
    m2 = approve_tabular_ontology_proposal(
        db_session,
        proposal=_proposal(db_session, table, config_v2),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {"id": "1", "first_name": "John", "school": "Ohio"},
                {"id": "2", "first_name": "Jane", "school": "Iowa"},
            ]
        },
    )
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=m2,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert run.status == "completed"
    by_name = {e.canonical_name: e for e in _entities(db_session, project)}
    assert by_name["John"].id == existing.id
    assert by_name["John"].properties["school"] == "Ohio"
    assert by_name["John"].source_mapping_id == m2.id
    assert by_name["Jane"].properties["school"] == "Iowa"


def test_a_mapping_version_run_before_the_takeover_fix_still_heals(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prod state: v2 already ran once under the old rule, rewriting the
    contributions under v2 while the entities stayed owned by v1. A later v2
    run must still write the new column onto those entities."""
    import backend.modules.ontology.tabular_mapping.materialization.entities as entities_mod

    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["recruit"]
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id", "first_name", "school"),
        pk_columns=["id"],
        row_count=1,
    )
    config_v1 = {
        "entity_type": "recruit",
        "display_name": "Recruit",
        "identity_columns": ["id"],
        "name_column": "first_name",
        "property_mappings": [],
        "allow_no_property_mappings": True,
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    m1 = approve_tabular_ontology_proposal(
        db_session,
        proposal=_proposal(db_session, table, config_v1),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    _patch_rows(monkeypatch, {table.id: [{"id": "1", "first_name": "John", "school": "Ohio"}]})
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=m1,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    config_v2 = dict(
        config_v1, property_mappings=[{"property": "school", "column": "school", "type": "string"}]
    )
    m2 = approve_tabular_ontology_proposal(
        db_session,
        proposal=_proposal(db_session, table, config_v2),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    with monkeypatch.context() as old_rule:
        old_rule.setattr(entities_mod, "_is_superseded_version_of", lambda *_a: False)
        # That release also added nothing to an entity another mapping owned.
        old_rule.setattr(entities_mod, "contribute_attached_properties", lambda *_a, **_k: None)
        materialize_tabular_ontology_mapping(
            db_session,
            mapping=m2,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )
    [stale] = _entities(db_session, project)
    assert "school" not in (stale.properties or {})

    materialize_tabular_ontology_mapping(
        db_session,
        mapping=m2,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    [healed] = _entities(db_session, project)
    assert healed.properties.get("school") == "Ohio"
