"""Typed property values: parsing, sync, and the extraction write path."""

from __future__ import annotations

import uuid
from datetime import date

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values import (
    parse_property_value,
    sync_entity_property_values,
)
from backend.tests.support.database_roles import system_scope


def _definition(
    db_session: Session,
    project: Project,
    name: str,
    value_type: str,
    **kwargs,
) -> OntologyPropertyDefinition:
    row = OntologyPropertyDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        value_type=value_type,
        **kwargs,
    )
    db_session.add(row)
    db_session.flush()
    return row


def test_parse_property_value_matrix() -> None:
    number = parse_property_value("1,200 students", value_type="number")
    assert number.parse_status == "parsed"
    assert number.value_number == 1200.0
    assert number.raw_text == "1,200 students"

    money = parse_property_value("$45,000.50", value_type="number")
    assert money.value_number == 45000.50

    year = parse_property_value("c. 1871", value_type="date")
    assert year.value_date == date(1871, 1, 1)

    full_date = parse_property_value("June 5, 1994", value_type="date")
    assert full_date.value_date == date(1994, 6, 5)

    yes = parse_property_value("Yes", value_type="boolean")
    assert yes.value_boolean is True

    enum = parse_property_value(
        "Wisconsin",
        value_type="enum",
        enum_values=["WI", "MN"],
        value_aliases={"Wisconsin": "WI"},
    )
    assert enum.value_text == "WI"

    # Park on failure: raw kept, typed columns NULL, still text-filterable.
    dirty = parse_property_value("about a dozen-ish", value_type="number")
    assert dirty.parse_status == "unparsed"
    assert dirty.value_number is None
    assert dirty.value_text == "about a dozen-ish"
    assert dirty.raw_text == "about a dozen-ish"


def test_sync_entity_property_values_is_idempotent_and_prunes(
    db_session: Session, project: Project
) -> None:
    _definition(db_session, project, "state", "string")
    _definition(db_session, project, "founded_year", "number")
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="organization",
        canonical_name="Acme",
        aliases=["Acme"],
        properties={
            "state": "WI",
            "founded_year": "1,871",
            "unknown_key": "still visible in JSONB, no typed row",
        },
        mention_count=1,
        source_documents=[],
    )
    db_session.add(entity)
    db_session.flush()

    changed = sync_entity_property_values(db_session, entity)
    db_session.commit()
    assert changed == 2

    rows = db_session.exec(
        select(OntologyPropertyValue).where(col(OntologyPropertyValue.entity_id) == entity.id)
    ).all()
    by_name = {row.property_name: row for row in rows}
    # Only canonical keys get typed rows (curated filter surface).
    assert set(by_name) == {"state", "founded_year"}
    assert by_name["state"].value_text == "WI"
    assert by_name["founded_year"].value_number == 1871

    # Idempotent: unchanged JSONB -> zero row churn.
    assert sync_entity_property_values(db_session, entity) == 0

    # Key removal prunes its typed row; value change re-parses.
    entity.properties = {"state": "MN"}
    db_session.add(entity)
    db_session.flush()
    changed = sync_entity_property_values(db_session, entity)
    db_session.commit()
    assert changed == 2  # state updated + founded_year deleted
    rows = db_session.exec(
        select(OntologyPropertyValue).where(col(OntologyPropertyValue.entity_id) == entity.id)
    ).all()
    assert len(rows) == 1
    assert rows[0].property_name == "state"
    assert rows[0].value_text == "MN"


def test_sync_preserves_and_indexes_long_text(db_session: Session, project: Project) -> None:
    _definition(db_session, project, "summary", "string")
    summary = "Complete regulatory evidence. " * 300
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="recall",
        canonical_name="Long-form recall",
        aliases=["Long-form recall"],
        properties={"summary": summary},
        mention_count=1,
        source_documents=[],
    )
    db_session.add(entity)
    db_session.flush()

    assert sync_entity_property_values(db_session, entity) == 1
    db_session.commit()

    row = db_session.exec(
        select(OntologyPropertyValue).where(
            col(OntologyPropertyValue.entity_id) == entity.id,
            col(OntologyPropertyValue.property_name) == "summary",
        )
    ).one()
    db_session.refresh(entity)
    assert entity.properties["summary"] == summary
    assert row.raw_text == summary
    assert row.value_text == summary.strip()


def test_registry_create_and_merge_sync_typed_rows(db_session: Session, project: Project) -> None:
    """create_entity keeps the typed index derived from the JSONB display model,
    and a logical merge leaves each typed row on the entity that carries it
    while typed filters present one hit for the survivor."""
    from backend.core.ontology.registry.core import create_entity
    from backend.modules.assets import AssetKind
    from backend.modules.assets.workspace_project_listing import list_project_assets
    from backend.modules.ontology.entity_survivors import survivor_ids
    from backend.modules.ontology.projection.contract import start_projection_run
    from backend.modules.ontology.property_filters import parse_property_filters
    from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch

    _definition(db_session, project, "state", "string")
    _definition(db_session, project, "county", "string")
    _run, envelope = start_projection_run(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test",
        write_scope="test",
    )
    keeper = create_entity(
        db_session,
        project.id,
        "organization",
        "Acme",
        properties={"state": "WI"},
        projection_envelope=envelope,
    )
    victim = create_entity(
        db_session,
        project.id,
        "organization",
        "Acme Corp",
        properties={"state": "WI", "county": "Dane"},
        projection_envelope=envelope,
    )
    db_session.commit()
    keeper_id, victim_id = keeper.id, victim.id
    assert (
        len(
            db_session.exec(
                select(OntologyPropertyValue).where(
                    col(OntologyPropertyValue.property_name) == "state"
                )
            ).all()
        )
        == 2
    )

    with system_scope(db_session):
        merge_entity_batch(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=keeper_id,
            duplicate_entity_ids=[victim_id],
            actor_id=None,
            canonical_name=None,
            note="same organization",
        )
    db_session.commit()
    db_session.expire_all()

    # The duplicate stays and answers to the keeper; its typed row stays with it.
    assert survivor_ids(db_session, project_id=project.id, entity_ids=[victim_id]) == {
        victim_id: keeper_id
    }
    rows = db_session.exec(
        select(OntologyPropertyValue).where(col(OntologyPropertyValue.property_name) == "state")
    ).all()
    assert {row.entity_id for row in rows} == {keeper_id, victim_id}
    # A typed filter reaches the merged organization once, through the survivor.
    hits = list_project_assets(
        db_session,
        project.id,
        entity_property_filters=parse_property_filters(["state:eq:WI"]),
        limit=50,
    )
    assert [asset.id for asset in hits] == [keeper_id]
    # A property only the duplicate carried is folded onto the survivor, and
    # the survivor's typed rows follow, so filtering on it finds the survivor.
    folded = list_project_assets(
        db_session,
        project.id,
        entity_property_filters=parse_property_filters(["county:eq:Dane"]),
        limit=50,
    )
    assert [asset.id for asset in folded] == [keeper_id]
    keeper_county = db_session.exec(
        select(OntologyPropertyValue).where(
            col(OntologyPropertyValue.entity_id) == keeper_id,
            col(OntologyPropertyValue.property_name) == "county",
        )
    ).one()
    assert keeper_county.value_text == "Dane"


def test_property_resolution_second_ring_canonical_defs(
    db_session: Session, project: Project
) -> None:
    """A canonical project-level definition binds a key on a type that has NOT
    attached it (cross-entity-set filtering), including via key aliases."""
    from backend.modules.ontology import create_type_definition
    from backend.modules.ontology.vocabulary_resolution import resolve_property_surface

    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="parish",
        display_name="Parish",
        description="A parish.",
    )
    _definition(db_session, project, "state", "string", aliases=["province", "st"])
    db_session.commit()

    direct = resolve_property_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="parish",
        raw_field="state",
        raw_value="WI",
    )
    assert direct.resolved is True
    assert direct.canonical_property_name == "state"

    via_alias = resolve_property_surface(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="parish",
        raw_field="Province",
        raw_value="WI",
    )
    assert via_alias.resolved is True
    assert via_alias.canonical_property_name == "state"


def test_type_definition_creation_seeds_canonical_defs(
    db_session: Session, project: Project
) -> None:
    from backend.modules.ontology import create_type_definition

    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="school",
        display_name="School",
        description="A school.",
        properties=[{"name": "enrollment", "type": "number", "temporal": False}],
    )
    db_session.commit()
    definition = db_session.exec(
        select(OntologyPropertyDefinition).where(
            col(OntologyPropertyDefinition.project_id) == project.id,
            col(OntologyPropertyDefinition.name) == "enrollment",
        )
    ).one()
    assert definition.value_type == "number"


def test_extraction_attaches_fields_and_qualifiers_end_to_end(
    db_session: Session, project: Project
) -> None:
    """The Mark requirement: extracted fields VISIBLY ATTACH. Canonical keys
    get typed rows; unknown keys still land verbatim in the JSONB display
    model; relation qualifiers become typed edge properties."""
    from backend.core.ontology.extraction.single_pass import persist_document_extraction
    from backend.models.documents.documents import Document
    from backend.models.knowledge.entities import EntityRelationship
    from backend.modules.ontology import create_relationship_type, create_type_definition
    from backend.modules.ontology.foundry.records import (
        DocumentExtraction,
        EntityRecord,
        RecordRelation,
    )

    for name in ("person", "organization"):
        create_type_definition(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.title(),
            description=f"A {name}.",
        )
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="employed_by",
        display_name="Employed By",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_one",
        description="A person is employed by an organization.",
    )
    _definition(db_session, project, "state", "string")
    _definition(db_session, project, "role_title", "string")
    db_session.commit()

    doc = Document(
        title="pv-test",
        source_path=f"/pv/{uuid.uuid4()}",
        mime_type="text/plain",
        project_id=project.id,
        tenant_id=project.tenant_id,
        processing_status="complete",
        chunk_count=0,
    )
    db_session.add(doc)
    db_session.flush()

    extraction = DocumentExtraction(
        document_id=str(doc.id),
        records=[
            EntityRecord(
                record_id="p1",
                canonical_name="Jane Roe",
                entity_type="person",
                attributes={"role_title": "Pastor", "shoe_size": "9"},
            ),
            EntityRecord(
                record_id="o1",
                canonical_name="Acme Corp",
                entity_type="organization",
                attributes={"state": "WI"},
            ),
        ],
        relations=[
            RecordRelation(
                subject_record_id="p1",
                predicate="employed_by",
                object_record_id="o1",
                polarity="asserted",
                evidence_context="Jane works at Acme.",
                qualifiers={"role_title": "Pastor"},
            ),
        ],
        extractor={"kind": "test", "model": "fake"},
    )
    result = persist_document_extraction(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_id=doc.id,
        extraction=extraction,
        embedding=None,
        project_relationships=True,
    )
    db_session.commit()
    assert result["created"] == 2

    jane = db_session.exec(select(Entity).where(col(Entity.canonical_name) == "Jane Roe")).one()
    # Canonical key resolved + typed; unknown key still VISIBLE in JSONB.
    assert jane.properties["role_title"] == "Pastor"
    assert jane.properties["shoe_size"] == "9"
    typed = {
        row.property_name: row
        for row in db_session.exec(
            select(OntologyPropertyValue).where(col(OntologyPropertyValue.entity_id) == jane.id)
        ).all()
    }
    assert "role_title" in typed
    assert "shoe_size" not in typed

    edge = db_session.exec(
        select(EntityRelationship)
        .where(EntityRelationship.relationship_type == "employed_by")
        .where(EntityRelationship.from_entity_id == jane.id)
    ).one()
    assert edge.properties["role_title"] == "Pastor"
    edge_typed = db_session.exec(
        select(OntologyPropertyValue).where(col(OntologyPropertyValue.relationship_id) == edge.id)
    ).all()
    assert [row.property_name for row in edge_typed] == ["role_title"]
