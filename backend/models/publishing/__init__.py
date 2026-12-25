import re
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import field_validator
from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ArchiveMixin, TenantMixin, TimestampMixin, UUIDMixin

PublicationVisibility = Literal["org", "personal"]
PublicationSourceType = Literal[
    "network",
    "document_workspace",
    "spreadsheet",
    "transform",
]

# DataCite's allowed resource-type categories, trimmed to the
# subset the product actually produces. Keeping it a literal
# means validators reject typos at write time rather than
# waiting for a DataCite API 4xx later.
CitationResourceType = Literal[
    "Dataset",
    "Report",
    "Text",
    "Software",
    "Workflow",
    "Collection",
    "Other",
]

# Dublin Core / DataCite identifier-relation vocabulary, trimmed.
RelatedIdentifierType = Literal["DOI", "URL", "Handle", "ISBN", "ISSN", "ARK"]
RelatedIdentifierRelation = Literal[
    "IsCitedBy",
    "Cites",
    "IsSupplementTo",
    "IsSupplementedBy",
    "IsContinuedBy",
    "Continues",
    "IsNewVersionOf",
    "IsPreviousVersionOf",
    "IsPartOf",
    "HasPart",
    "References",
    "IsReferencedBy",
]

# ORCID iD: four 4-digit groups, last digit may be X (checksum).
_ORCID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")


class CitationCreator(SQLModel):
    """One author/creator on a publication citation. Keeps the
    minimum DataCite requires (name) + the most-asked-for
    optional (ORCID). Affiliation + givenName/familyName split
    land when a downstream export format demands them; keeping
    the struct small now makes JSON storage cheap and the
    DataCite submission body straightforward to assemble."""

    name: str = Field(min_length=1, max_length=512)
    orcid: Optional[str] = Field(default=None, max_length=32)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("creator name must not be empty")
        return trimmed

    @field_validator("orcid")
    @classmethod
    def _normalize_orcid(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            return None
        if not _ORCID_RE.match(trimmed):
            raise ValueError(
                "ORCID must match 0000-0000-0000-0000 (with optional X "
                f"last digit); got {trimmed!r}"
            )
        return trimmed


class CitationRelatedIdentifier(SQLModel):
    """A related-identifier entry — the glue that links a
    publication to its upstream/downstream citations in the
    wider literature graph."""

    identifier: str = Field(min_length=1, max_length=512)
    identifier_type: RelatedIdentifierType
    relation: RelatedIdentifierRelation


class CitationMetadata(SQLModel):
    """DDI / Dublin Core / DataCite-compatible citation metadata.

    Every field except ``creators`` and ``title`` is optional —
    the minimum DataCite submission needs creator + title +
    publisher + publicationYear, but 11.2's generator will fill
    publisher/year from the tenant config + row timestamp when
    they're absent, so the authoring burden here is light.

    Storage: serialized to the JSONB column
    ``PublishedDataset.citation_metadata``. Read back via
    ``CitationMetadata.model_validate(row.citation_metadata)``
    so the same validators run on both write and read — catches
    JSON that was hand-edited to an invalid shape.
    """

    creators: list[CitationCreator] = Field(default_factory=list)
    title: Optional[str] = Field(default=None, max_length=1024)
    publisher: Optional[str] = Field(default=None, max_length=512)
    publication_year: Optional[int] = Field(default=None, ge=1600, le=9999)
    version: Optional[str] = Field(default=None, max_length=64)
    license: Optional[str] = Field(default=None, max_length=256)
    subjects: list[str] = Field(default_factory=list)
    abstract: Optional[str] = Field(default=None, max_length=16384)
    resource_type: Optional[CitationResourceType] = None
    # Populated after a successful DataCite mint. Kept
    # on the same blob so one read fetches the full citation
    # picture (fewer round trips on the publication detail page).
    doi: Optional[str] = Field(default=None, max_length=256)
    related_identifiers: list[CitationRelatedIdentifier] = Field(default_factory=list)

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("subjects")
    @classmethod
    def _dedup_subjects(cls, value: list[str]) -> list[str]:
        # Preserve order, strip whitespace, drop empties and
        # duplicates. Users often paste subjects from word-
        # processed lists that leave trailing spaces + dupes.
        seen: set[str] = set()
        out: list[str] = []
        for subject in value:
            cleaned = subject.strip()
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            out.append(cleaned)
        return out

    @field_validator("doi")
    @classmethod
    def _normalize_doi(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            return None
        # DOIs always start with ``10.`` and carry a ``/``. This
        # is the DataCite DOI format pattern; a raw URL prefix
        # like ``https://doi.org/`` is stripped so the stored
        # value is the canonical identifier.
        for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
            if trimmed.lower().startswith(prefix):
                # Trim again after the slice — users copy-pasting
                # from citation managers routinely get ``doi: ``
                # with a trailing space after the colon.
                trimmed = trimmed[len(prefix) :].strip()
                break
        if not trimmed.startswith("10.") or "/" not in trimmed:
            raise ValueError(f"DOI must look like '10.xxxx/yyyy'; got {trimmed!r}")
        return trimmed


class PublishedDataset(UUIDMixin, TimestampMixin, TenantMixin, ArchiveMixin, SQLModel, table=True):
    """A frozen, point-in-time snapshot of a workspace exposed to chat.

    Polymorphic over `source_type` (network, document workspace, ...). Each
    source type registers a PublishAdapter that knows how to build and
    later read its `payload`. No hard FK on `source_id` since source
    tables vary; the snapshot is self-contained via `payload` and
    `source_name_at_publish`.

    Lineage: ``parent_publication_id`` points to the artifact this one
    was derived from (copy-on-open + re-publish flow). Rows form a DAG
    rooted at each originating publication. Rows are write-once — once
    inserted, only DELETE is allowed.
    """

    __tablename__ = "published_datasets"

    project_id: uuid.UUID = Field(foreign_key="projects.id", index=True)
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    source_type: str = Field(max_length=32, index=True)
    source_id: Optional[uuid.UUID] = Field(default=None, index=True)
    source_name_at_publish: str = Field(max_length=1024)
    published_by: uuid.UUID = Field(foreign_key="users.id", index=True)
    visibility: str = Field(max_length=16)
    label: str = Field(max_length=512)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    schema_version: int = Field(default=1)
    payload: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
    )
    parent_publication_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("published_datasets.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    # Citation-ready metadata (DDI / Dublin Core / DataCite-compat).
    # Nullable — callers populate on demand via the citation
    # generator or the admin metadata editor. See ``CitationMetadata``
    # below for the validated shape.
    citation_metadata: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    # Immutable checkpoint anchor. When publish() runs the per-kind
    # snapshot recorder it stores the resulting ``asset_versions``
    # row id here so the citation can surface a stable version
    # number + capture timestamp. Nullable — source types without a
    # recorder (network) leave these NULL and the
    # publication is still valid (the ``payload`` is the
    # self-contained checkpoint).
    #
    # ON DELETE RESTRICT: a publication is a citation contract — a
    # reader following a DOI must always see "Version N, retrieved
    # X". The previous SET NULL silently un-pinned the publication
    # when a version was deleted, breaking that contract without any
    # operator visibility. RESTRICT forces the operator to remove
    # the pin (or rescind the publication) before deleting the
    # version, surfacing the conflict.
    pinned_asset_version_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_versions.id", ondelete="RESTRICT"),
            nullable=True,
            index=True,
        ),
    )
    pinned_asset_kind: Optional[str] = Field(default=None, max_length=64)


class PublishedDatasetCreate(SQLModel):
    source_type: PublicationSourceType
    source_id: uuid.UUID
    visibility: PublicationVisibility
    label: str = Field(min_length=1, max_length=512)
    description: Optional[str] = Field(default=None, max_length=4096)
    # When the publish originates from a chat that was seeded from an
    # existing artifact, the frontend passes the conversation id here
    # so the new row auto-links into the lineage DAG via
    # ``parent_publication_id``. Lineage-unaware callers (admin panel,
    # direct API) can leave this unset.
    from_conversation_id: Optional[uuid.UUID] = Field(default=None)

    @field_validator("label")
    @classmethod
    def normalize_label(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("label must not be empty")
        return trimmed

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None


class PublishedDatasetRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID] = None
    source_type: PublicationSourceType
    source_id: Optional[uuid.UUID]
    source_name_at_publish: str
    published_by: uuid.UUID
    visibility: PublicationVisibility
    label: str
    description: Optional[str]
    schema_version: int
    created_at: datetime
    updated_at: datetime
    parent_publication_id: Optional[uuid.UUID] = None
    descendant_count: int = 0
    # Per-source-type discriminator extracted from ``payload.source_kind``.
    # Network publications use this to distinguish mapping-sourced
    # snapshots ("mapping") from entity-graph snapshots ("entities") so
    # the frontend dataset switcher can route each to the correct viewer
    # without fetching the full payload. Optional because old rows that
    # predate the discriminator have no value and other source types may
    # not declare one.
    source_kind: Optional[str] = None


class PinnedVersionInfo(SQLModel):
    """Human-facing summary of the ``asset_versions`` row a
    publication is anchored to. Surfaced on the detail endpoint so
    the frontend + citation formatters can render "Version 3,
    retrieved 2026-04-19" without a second round trip.

    Kept minimal on purpose — the full snapshot is available via
    ``GET /{asset-path}/{asset_id}/versions/{version_id}`` for
    anyone who wants to inspect it.
    """

    version_id: uuid.UUID
    version_number: int
    captured_at: datetime
    asset_kind: str
    label: Optional[str] = None


class PublishedDatasetDetail(PublishedDatasetRead):
    """Read model including the frozen payload. Use sparingly — payloads can be large."""

    payload: dict[str, Any]
    # Nullable — older publications have no citation metadata yet.
    # Exposed here so the /publications/{id} endpoint can surface
    # it to the admin UI + the 11.2 citation formatter without
    # a second round trip.
    citation_metadata: Optional[dict[str, Any]] = None
    # Populated by the detail endpoint from the pinned asset
    # version row. ``None`` when the publication predates 12.7 or
    # was published against a source type without a snapshot
    # recorder.
    pinned_version: Optional[PinnedVersionInfo] = None


class PublicationLineage(SQLModel):
    """Ancestors, current, descendants, and siblings for a publication.

    Ancestors walk upward (parent, grandparent, ...). Children are
    direct descendants. Siblings share the same parent. Lists are
    ordered by ``created_at`` ascending within each group.
    """

    current: PublishedDatasetRead
    ancestors: list[PublishedDatasetRead]
    children: list[PublishedDatasetRead]
    siblings: list[PublishedDatasetRead]
