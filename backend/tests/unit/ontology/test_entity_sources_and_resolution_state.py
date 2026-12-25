"""Entity source listings and per-entity resolution coverage state."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.entity_source_links import attach_entity_sources
from backend.modules.ontology.entity_sources import entity_source_listing
from backend.modules.ontology.resolution.status import (
    RESOLUTION_STATE_PENDING,
    RESOLUTION_STATE_RESOLVED,
    RESOLUTION_STATE_UNGOVERNED,
    entity_resolution_state,
)


def _entity(
    db_session: Session,
    project: Project,
    name: str,
    *,
    entity_type: str = "person",
    properties: dict | None = None,
    source_documents: list[str] | None = None,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties=properties or {},
        mention_count=1,
        source_documents=source_documents or [],
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def test_source_listing_resolves_provenance_across_sibling_entities(
    db_session: Session, project: Project
) -> None:
    # A merged entity knows both docs but carries only doc-1's url/title.
    merged = _entity(
        db_session,
        project,
        "Jarvon Caldwell",
        properties={
            "__source_document__": "doc-1",
            "__source_url__": "https://example.com/jarvon",
            "__source_title__": "Jarvon Caldwell - Profile",
        },
        source_documents=["doc-1", "doc-2", "doc-3"],
    )
    # A sibling extracted from doc-2 still carries doc-2's provenance.
    _entity(
        db_session,
        project,
        "Jacksonville State",
        properties={
            "__source_document__": "doc-2",
            "__source_url__": "https://example.com/jsu",
            "__source_title__": "Jacksonville State Gamecocks",
        },
    )

    listing = entity_source_listing(db_session, merged)

    by_doc = {row["document_id"]: row for row in listing}
    assert set(by_doc) == {"doc-1", "doc-2", "doc-3"}
    assert by_doc["doc-1"]["url"] == "https://example.com/jarvon"
    assert by_doc["doc-2"]["title"] == "Jacksonville State Gamecocks"
    # Documents nobody can describe still appear, so the listing always
    # accounts for every source.
    assert by_doc["doc-3"]["url"] is None
    assert by_doc["doc-3"]["title"] is None


def test_source_listing_titles_real_document_assets(db_session: Session, project: Project) -> None:
    # An entity extracted from a real project document asset carries no
    # crawl-style provenance property, so its title must resolve from the
    # documents table rather than falling back to the raw id.
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Meridian Industrial - Master Services Agreement",
        source_path="meridian-msa.pdf",
    )
    db_session.add(document)
    db_session.flush()

    entity = _entity(
        db_session,
        project,
        "Meridian Industrial LLC",
        entity_type="customer",
        source_documents=[str(document.id)],
    )

    listing = entity_source_listing(db_session, entity)

    assert len(listing) == 1
    assert listing[0]["document_id"] == str(document.id)
    assert listing[0]["title"] == "Meridian Industrial - Master Services Agreement"
    assert listing[0]["url"] is None


def test_source_listing_keeps_sibling_title_over_document_asset(
    db_session: Session, project: Project
) -> None:
    # Crawl provenance from a sibling entity is the entity's own recorded
    # title and wins over the document asset's title for the same source.
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Asset filename.pdf",
        source_path="asset.pdf",
    )
    db_session.add(document)
    db_session.flush()
    doc_id = str(document.id)

    entity = _entity(
        db_session,
        project,
        "Jarvon Caldwell",
        properties={
            "__source_document__": doc_id,
            "__source_title__": "Jarvon Caldwell - Profile",
        },
        source_documents=[doc_id],
    )

    listing = entity_source_listing(db_session, entity)

    assert listing[0]["title"] == "Jarvon Caldwell - Profile"


def test_source_listing_empty_without_source_documents(
    db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project, "No Sources")
    assert entity_source_listing(db_session, entity) == []


def test_source_listing_includes_attached_datatable_row(
    db_session: Session, project: Project, admin_user: User
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Official roster source registry",
        pg_table_name="attached_source_registry",
        source_path="https://example.edu/rowing/roster",
    )
    db_session.add(table)
    db_session.flush()
    entity = _entity(db_session, project, "Wisconsin Women's Rowing")
    links = attach_entity_sources(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        assignments=[
            {
                "entity_id": str(entity.id),
                "source_asset_kind": "datatable",
                "source_asset_id": str(table.id),
                "source_locator": {"identity": {"school": "Wisconsin"}},
            }
        ],
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            user_id=admin_user.id,
        ),
    )

    listing = entity_source_listing(db_session, entity)

    assert listing == [
        {
            "document_id": None,
            "source_link_id": str(links[0].id),
            "asset_kind": "datatable",
            "asset_id": str(table.id),
            "locator": {"identity": {"school": "Wisconsin"}},
            "url": "https://example.edu/rowing/roster",
            "title": "Official roster source registry",
            "association": "attached",
        }
    ]


def _contract(db_session: Session, project: Project, entity_type: str) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        strategy="probabilistic_auto",
        enabled=True,
        activation_gate_config={"enabled": True},
    )
    db_session.add(contract)
    db_session.flush()
    return contract


def test_resolution_state_ungoverned_without_contract(
    db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project, "Florida State", entity_type="university")
    assert entity_resolution_state(db_session, entity) == RESOLUTION_STATE_UNGOVERNED


def test_resolution_state_pending_until_run_completes_after_creation(
    db_session: Session, project: Project
) -> None:
    _contract(db_session, project, "person")
    entity = _entity(db_session, project, "Jorin Wexcombe")
    assert entity_resolution_state(db_session, entity) == RESOLUTION_STATE_PENDING


def test_resolution_state_resolved_after_completed_run(
    db_session: Session, project: Project
) -> None:
    contract = _contract(db_session, project, "person")
    entity = _entity(db_session, project, "Jorin Wexcombe")
    db_session.add(
        EntityResolutionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=1,
            entity_type_name="person",
            status="completed",
        )
    )
    db_session.flush()
    assert entity_resolution_state(db_session, entity) == RESOLUTION_STATE_RESOLVED


def test_resolution_state_governed_by_wildcard_contract_and_run(
    db_session: Session, project: Project
) -> None:
    # The wildcard contract governs every concrete type: entities must read
    # pending (not ungoverned) before a run, and resolved after a '*' run.
    contract = _contract(db_session, project, "*")
    entity = _entity(db_session, project, "Jorin Wexcombe")
    assert entity_resolution_state(db_session, entity) == RESOLUTION_STATE_PENDING

    db_session.add(
        EntityResolutionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=1,
            entity_type_name="*",
            status="completed",
        )
    )
    db_session.flush()
    assert entity_resolution_state(db_session, entity) == RESOLUTION_STATE_RESOLVED


def test_branch_inherits_resolution_for_main_entity_and_its_working_copy(
    db_session: Session, project: Project
) -> None:
    from datetime import datetime, timezone

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.modules.project_branches.copy_on_write import ensure_working_copy

    contract = _contract(db_session, project, "person")
    entity = _entity(db_session, project, "Resolved on Main")
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=1,
        entity_type_name="person",
        status="completed",
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Coverage branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add_all([run, branch])
    db_session.commit()
    with selected_branch_scope(branch.id):
        assert entity_resolution_state(db_session, entity) == RESOLUTION_STATE_RESOLVED
        copy = ensure_working_copy(
            db_session, entity, resource_kind="entity", display_name=entity.canonical_name
        )
        assert entity_resolution_state(db_session, copy) == RESOLUTION_STATE_RESOLVED


def test_new_branch_entity_cannot_borrow_a_later_main_resolution_run(
    db_session: Session, project: Project
) -> None:
    from datetime import datetime, timezone

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    contract = _contract(db_session, project, "person")
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Isolated coverage",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        entity = _entity(db_session, project, "Only on the branch")
        db_session.commit()
    db_session.add(
        EntityResolutionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=1,
            entity_type_name="person",
            status="completed",
        )
    )
    db_session.commit()
    with selected_branch_scope(branch.id):
        assert entity_resolution_state(db_session, entity) == RESOLUTION_STATE_PENDING
