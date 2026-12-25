"""Tabular ontology materialization integration tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


def test_materialization_contributions_retain_full_visible_source_row(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["trial"]
    )
    table = _datatable(
        db_session,
        project,
        name="Trial Evidence",
        columns=_columns("nct_id", "brief_title", "unmapped_note", "__row_id"),
        pk_columns=["nct_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="trial",
        identity_columns=["nct_id"],
        name_column="brief_title",
        property_mappings=[],
    )
    mapping.mapping_config = {**mapping.mapping_config, "allow_no_property_mappings": True}
    db_session.add(mapping)
    db_session.commit()
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {
                    "nct_id": "NCT00000001",
                    "brief_title": "Semaglutide trial",
                    "unmapped_note": "retained for source recovery",
                    "__row_id": "internal-1",
                }
            ]
        },
    )

    materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    contribution = db_session.scalars(
        select(EntityTabularContribution).where(
            col(EntityTabularContribution.mapping_id) == mapping.id
        )
    ).one()
    assert contribution.source_columns == {
        "nct_id": "NCT00000001",
        "brief_title": "Semaglutide trial",
        "unmapped_note": "retained for source recovery",
    }


def test_rematerialize_purges_properties_removed_from_mapping(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the operator removes a property from mapping_config and
    re-materializes, the existing entity must lose that key. Pre-fix
    the materializer did dict.update (purely additive), so a removed
    property would linger forever. Validates the post-loop purge step."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["recruit"]
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id", "first_name", "position"),
        pk_columns=["id"],
        row_count=1,
    )
    config_v1 = {
        "entity_type": "recruit",
        "display_name": "Recruit",
        "identity_columns": ["id"],
        "name_column": None,
        "property_mappings": [
            {"property": "first_name", "column": "first_name", "type": "string"},
            {"property": "position", "column": "position", "type": "string"},
        ],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    proposal_v1 = _proposal(db_session, table, config_v1)
    mapping_v1 = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal_v1,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    _patch_rows(
        monkeypatch,
        {table.id: [{"id": "1", "first_name": "John", "position": "PG"}]},
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping_v1,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    entity = _entities(db_session, project)[0]
    assert entity.properties.get("first_name") == "John"
    assert entity.properties.get("position") == "PG"

    # Operator drops the position property from the mapping config.
    config_v2 = dict(
        config_v1,
        property_mappings=[
            {"property": "first_name", "column": "first_name", "type": "string"},
        ],
    )
    proposal_v2 = _proposal(db_session, table, config_v2)
    mapping_v2 = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal_v2,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping_v2,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    db_session.refresh(entity)
    assert entity.properties.get("first_name") == "John", "first_name still declared, must remain"
    assert "position" not in entity.properties, (
        "position dropped from mapping_config; purge must remove it from entity"
    )
    assert "_tabular" in entity.properties, "_tabular metadata must be preserved across purge"


def test_rematerialize_skips_purge_for_multi_contributor_entity(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If an entity has contributions from a mapping on a different
    DataTable (entity-resolution merge across tables), removing a
    property from THIS mapping's config must NOT trigger a purge --
    the other contributor may still declare that key.

    The materializer's lineage cleanup deletes contributions from
    superseded predecessors of THIS mapping (same datatable). It
    does NOT touch contributions from a foreign mapping on a
    different datatable, so the safety gate fires for the
    cross-table case. Test simulates the foreign contribution by
    inserting a stub EntityTabularContribution with a different
    datatable_id + mapping_id pointing at the same entity."""
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["recruit"]
    )
    table = _datatable(
        db_session,
        project,
        name="Recruits",
        columns=_columns("id", "first_name", "position"),
        pk_columns=["id"],
        row_count=1,
    )
    config_v1 = {
        "entity_type": "recruit",
        "display_name": "Recruit",
        "identity_columns": ["id"],
        "name_column": None,
        "property_mappings": [
            {"property": "first_name", "column": "first_name", "type": "string"},
            {"property": "position", "column": "position", "type": "string"},
        ],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    proposal_v1 = _proposal(db_session, table, config_v1)
    mapping_v1 = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal_v1,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    _patch_rows(
        monkeypatch,
        {table.id: [{"id": "1", "first_name": "John", "position": "PG"}]},
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping_v1,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    entity = _entities(db_session, project)[0]
    assert entity.properties.get("position") == "PG"

    # Simulate a foreign-mapping contribution: another DataTable's
    # mapping that resolved to this same entity. Bypasses the FK on
    # mapping_id by skipping ORM (raw insert via the table's metadata
    # would fail too). Use a real second DataTable + mapping for the
    # FKs but no materialization run.
    other_table = _datatable(
        db_session,
        project,
        name="Other Source",
        columns=_columns("id"),
        pk_columns=["id"],
    )
    other_config = {
        "entity_type": "recruit",
        "display_name": "Recruit Foreign",
        "identity_columns": ["id"],
        "name_column": None,
        "property_mappings": [
            {"property": "position", "column": "id", "type": "string"},
        ],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(other_table),
    }
    other_proposal = _proposal(db_session, other_table, other_config)
    other_mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=other_proposal,
        datatable=other_table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    # Materialize the foreign mapping so it has a real run row, then
    # synthesize a contribution from it pointing at OUR entity (real
    # path: entity resolution would merge the foreign mapping's
    # entity into ours; the contribution then survives the merge).
    _patch_rows(monkeypatch, {table.id: [], other_table.id: [{"id": "1"}]})
    foreign_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=other_mapping,
        datatable=other_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.add(
        EntityTabularContribution(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=other_table.id,
            mapping_id=other_mapping.id,
            materialization_run_id=foreign_run.id,
            entity_id=entity.id,
            row_key="foreign-row-merged",
            source_columns={"position": "from-other-source"},
            identity_values={"id": "1"},
        )
    )
    db_session.flush()

    # Operator drops position from THIS mapping. Re-materialize.
    config_v2 = dict(
        config_v1,
        property_mappings=[
            {"property": "first_name", "column": "first_name", "type": "string"},
        ],
    )
    proposal_v2 = _proposal(db_session, table, config_v2)
    mapping_v2 = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal_v2,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    _patch_rows(
        monkeypatch,
        {table.id: [{"id": "1", "first_name": "John", "position": "PG"}]},
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping_v2,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    db_session.refresh(entity)
    # Foreign contribution exists -> safety gate skips the purge.
    # position lingers (the other mapping might still declare it).
    # This is the conservative "safety > completeness" stance --
    # surgical cross-mapping purge would require reading every
    # other contributor's mapping_config, out of scope.
    assert entity.properties.get("position") == "PG", (
        "Multi-contributor entities skip purge entirely; position "
        "stays even though THIS mapping removed it."
    )


def test_two_mappings_with_same_identity_dont_steal_each_others_entities(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bug being fixed: when two mappings on one DataTable use the
    same identity_columns but different entity_types, the materializer
    used to compute the same row_key for both (row_key was
    hash(datatable_id, identities) only) and the second mapping's
    materialization would reuse the first's entities -- overwriting
    entity_type from 'recruit' to 'college'.

    Fix: scope _lookup_existing_contributions by entity_type via JOIN
    to mapping_config->>'entity_type'. Each mapping now sees its own
    existing-dict and they don't collide."""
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
        columns=_columns("id", "first_name", "origin_name"),
        pk_columns=["id"],
        row_count=2,
    )
    recruit_config = {
        "entity_type": "recruit",
        "display_name": "Recruit",
        "identity_columns": ["id"],
        "name_column": "first_name",
        "property_mappings": [
            {"property": "first_name", "column": "first_name", "type": "string"},
        ],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    college_config = {
        "entity_type": "college",
        "display_name": "College",
        # SAME identity columns as the recruit mapping -- the
        # specific case the bug was about. Prior to the multi-mapping
        # fix this would collide on row_key.
        "identity_columns": ["id"],
        "name_column": "origin_name",
        "property_mappings": [
            {"property": "origin_name", "column": "origin_name", "type": "string"},
        ],
        "relationship_mappings": [],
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
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {"id": "1", "first_name": "John", "origin_name": "Duke"},
                {"id": "2", "first_name": "Jane", "origin_name": "UNC"},
            ]
        },
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=recruit_mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    materialize_tabular_ontology_mapping(
        db_session,
        mapping=college_mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    entities_by_type: dict[str, list[Entity]] = {}
    for entity in _entities(db_session, project):
        entities_by_type.setdefault(entity.entity_type, []).append(entity)

    assert sorted(entities_by_type.keys()) == ["college", "recruit"], (
        "Both entity types must be represented; college mapping must "
        "not have overwritten the recruit entities."
    )
    recruit_names = sorted(e.canonical_name for e in entities_by_type["recruit"])
    college_names = sorted(e.canonical_name for e in entities_by_type["college"])
    assert recruit_names == ["Jane", "John"]
    assert college_names == ["Duke", "UNC"]
