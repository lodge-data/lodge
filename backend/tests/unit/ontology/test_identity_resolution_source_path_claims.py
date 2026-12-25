from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind


def test_source_path_claim_extraction_is_entity_type_scoped() -> None:
    publication_claims = ir.extract_identifier_claims_from_source_path(
        entity_type_name="publication",
        source_path="cccccccc-0000-4000-8000-000000000005:openalex_works:W4391521554.txt",
    )
    publication_by_namespace = {claim.namespace_name: claim for claim in publication_claims}

    author_claims = ir.extract_identifier_claims_from_source_path(
        entity_type_name="author",
        source_path="cccccccc-0000-4000-8000-000000000005:openalex_works:W4391521554.txt",
    )

    assert publication_by_namespace["openalex_work_id"].normalized_value == "W4391521554"
    assert author_claims == []


def test_identifier_claim_backfill_uses_document_source_path_for_valid_entity_type(
    db_session: Session,
    project: Project,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Treat Obesity to Treat Type 2 Diabetes Mellitus",
        source_path="source-asset:openalex_works:W4391521554.txt",
        mime_type="text/plain",
    )
    publication = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Treat Obesity to Treat Type 2 Diabetes Mellitus",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    author = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Jane Smith",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    db_session.add_all([document, publication, author])
    db_session.commit()

    inserted = ir.backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )

    claims = db_session.exec(
        select(EntityIdentifierClaim)
        .where(col(EntityIdentifierClaim.project_id) == project.id)
        .order_by(col(EntityIdentifierClaim.entity_type_name))
    ).all()
    assert inserted == 1
    claim_keys = [
        (claim.entity_id, claim.entity_type_name, claim.namespace_name) for claim in claims
    ]
    assert claim_keys == [(publication.id, "publication", "openalex_work_id")]
    assert claims[0].normalized_value == "W4391521554"
    assert claims[0].metadata_json == {
        "source": "source_asset.source_path",
        "source_path": "source-asset:openalex_works:W4391521554.txt",
    }


def test_identifier_claim_backfill_scopes_all_types_for_wildcard(
    db_session: Session,
    project: Project,
) -> None:
    """The wildcard contract backfills claims with entity_type_name='*';
    normalizing '*' to '' used to match zero entities and materialize
    nothing."""

    publication = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Treat Obesity to Treat Type 2 Diabetes Mellitus",
        aliases=[],
        properties={"doi": "10.1000/wildcard-backfill"},
        mention_count=1,
    )
    db_session.add(publication)
    db_session.commit()

    inserted = ir.backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
    )

    claims = db_session.exec(
        select(EntityIdentifierClaim).where(col(EntityIdentifierClaim.project_id) == project.id)
    ).all()
    assert inserted == 1
    claim_keys = [
        (claim.entity_id, claim.entity_type_name, claim.namespace_name) for claim in claims
    ]
    assert claim_keys == [(publication.id, "publication", "doi")]
