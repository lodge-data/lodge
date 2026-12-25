"""Tests for citation metadata validators + service helpers."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.publishing import (
    CitationCreator,
    CitationMetadata,
    CitationRelatedIdentifier,
    PublishedDataset,
)
from backend.modules.publishing import (
    CitationMetadataError,
    get_citation_metadata,
    set_citation_metadata,
)

pytestmark = pytest.mark.unit


def _seed_publication(db_session: Session, project: Project) -> PublishedDataset:
    pub = PublishedDataset(
        id=uuid.uuid4(),
        project_id=project.id,
        source_type="document_workspace",
        source_id=None,
        source_name_at_publish="Test workspace",
        published_by=project.owner_id,
        visibility="org",
        label="Test pub",
    )
    db_session.add(pub)
    db_session.commit()
    db_session.refresh(pub)
    return pub


class TestCitationCreator:
    def test_happy_path(self) -> None:
        c = CitationCreator(name="Jane Doe", orcid="0000-0001-2345-6789")
        assert c.name == "Jane Doe"
        assert c.orcid == "0000-0001-2345-6789"

    def test_orcid_with_X_checksum(self) -> None:
        c = CitationCreator(name="X", orcid="0000-0001-2345-678X")
        assert c.orcid == "0000-0001-2345-678X"

    def test_orcid_without_dashes_rejected(self) -> None:
        with pytest.raises(ValidationError):
            CitationCreator(name="X", orcid="0000000123456789")

    def test_orcid_lowercase_x_rejected(self) -> None:
        # DataCite requires uppercase X. Silently lowercasing
        # would mask a bad paste from the user.
        with pytest.raises(ValidationError):
            CitationCreator(name="X", orcid="0000-0001-2345-678x")

    def test_orcid_empty_string_becomes_none(self) -> None:
        # Form submissions often deliver "" for unset fields.
        c = CitationCreator(name="X", orcid="")
        assert c.orcid is None

    def test_name_stripped(self) -> None:
        c = CitationCreator(name="  Jane  ")
        assert c.name == "Jane"

    def test_empty_name_rejected(self) -> None:
        with pytest.raises(ValidationError):
            CitationCreator(name="   ")


class TestCitationMetadata:
    def test_all_optional_fields_may_be_absent(self) -> None:
        m = CitationMetadata()
        assert m.creators == []
        assert m.title is None
        assert m.doi is None

    def test_publication_year_range(self) -> None:
        CitationMetadata(publication_year=2026)
        with pytest.raises(ValidationError):
            CitationMetadata(publication_year=999)
        with pytest.raises(ValidationError):
            CitationMetadata(publication_year=10000)

    def test_subjects_dedup_and_trim(self) -> None:
        m = CitationMetadata(
            subjects=["privacy ", "Privacy", " privacy", "ethics"],
        )
        # Whitespace stripped, exact duplicates dropped, order preserved.
        assert m.subjects == ["privacy", "Privacy", "ethics"]

    def test_doi_strips_url_prefix(self) -> None:
        m = CitationMetadata(doi="https://doi.org/10.1234/abcd")
        assert m.doi == "10.1234/abcd"

    def test_doi_strips_doi_prefix(self) -> None:
        m = CitationMetadata(doi="doi:10.1234/abcd")
        assert m.doi == "10.1234/abcd"

    def test_doi_invalid_format_rejected(self) -> None:
        with pytest.raises(ValidationError):
            CitationMetadata(doi="not-a-doi")
        with pytest.raises(ValidationError):
            CitationMetadata(doi="10.1234")  # no slash

    def test_doi_tolerates_whitespace_after_prefix(self) -> None:
        # Users copy-pasting from citation managers often get
        # "doi: 10.x" with a space after the colon. The
        # validator strips both outside the prefix AND after
        # the slice so common paste artifacts round-trip.
        m = CitationMetadata(doi="doi: 10.1234/abcd")
        assert m.doi == "10.1234/abcd"

    def test_doi_uppercase_url_prefix_stripped(self) -> None:
        m = CitationMetadata(doi="HTTPS://DOI.ORG/10.1234/abcd")
        assert m.doi == "10.1234/abcd"

    def test_resource_type_enum_enforced(self) -> None:
        CitationMetadata(resource_type="Dataset")
        with pytest.raises(ValidationError):
            CitationMetadata(resource_type="NotARealType")

    def test_related_identifier_types_enforced(self) -> None:
        CitationMetadata(
            related_identifiers=[
                CitationRelatedIdentifier(
                    identifier="10.1/x",
                    identifier_type="DOI",
                    relation="IsSupplementTo",
                ),
            ],
        )
        with pytest.raises(ValidationError):
            CitationRelatedIdentifier(
                identifier="x",
                identifier_type="TwitterHandle",  # type: ignore[arg-type]
                relation="IsSupplementTo",
            )


class TestServiceHelpers:
    def test_get_missing_publication_raises(self, db_session: Session) -> None:
        with pytest.raises(CitationMetadataError, match="not found"):
            get_citation_metadata(db_session, uuid.uuid4())

    def test_get_returns_none_when_unpopulated(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        assert get_citation_metadata(db_session, pub.id) is None

    def test_set_then_get_roundtrips(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        meta = CitationMetadata(
            creators=[CitationCreator(name="Alice", orcid="0000-0001-2345-6789")],
            title="Testing Publication",
            publisher="Lodge",
            publication_year=2026,
            subjects=["privacy", "ethics"],
            resource_type="Report",
            doi="10.1234/abcd",
        )
        set_citation_metadata(db_session, pub.id, meta)
        db_session.commit()
        roundtripped = get_citation_metadata(db_session, pub.id)
        assert roundtripped is not None
        assert roundtripped.title == "Testing Publication"
        assert roundtripped.creators[0].name == "Alice"
        assert roundtripped.doi == "10.1234/abcd"
        assert roundtripped.subjects == ["privacy", "ethics"]

    def test_set_overwrites_existing(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        set_citation_metadata(
            db_session,
            pub.id,
            CitationMetadata(title="v1"),
        )
        db_session.commit()
        set_citation_metadata(
            db_session,
            pub.id,
            CitationMetadata(title="v2"),
        )
        db_session.commit()
        current = get_citation_metadata(db_session, pub.id)
        assert current is not None
        assert current.title == "v2"

    def test_set_missing_publication_raises(self, db_session: Session) -> None:
        with pytest.raises(CitationMetadataError, match="not found"):
            set_citation_metadata(
                db_session,
                uuid.uuid4(),
                CitationMetadata(title="x"),
            )


class TestReadValidatesDriftedJson:
    def test_invalid_stored_json_raises_validation_error(
        self, db_session: Session, project: Project
    ) -> None:
        # Simulate hand-edited JSONB that violates the schema —
        # should fail loudly on read, not silently mismatch
        # downstream consumers (11.2 citation formatter, 11.3
        # DataCite submitter).
        pub = _seed_publication(db_session, project)
        pub.citation_metadata = {"publication_year": 42}  # out of range
        db_session.add(pub)
        db_session.commit()
        with pytest.raises(ValidationError):
            get_citation_metadata(db_session, pub.id)
