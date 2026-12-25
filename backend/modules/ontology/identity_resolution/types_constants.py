"""Default namespace registry, entity-type defaults, errors, and result dataclasses."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityGraphRevision,
    EntityResolutionCandidate,
    EntityResolutionRun,
)

IDENTITY_NAMESPACE_CHANGED_EVENT = "entity.identifier_claim.changed"
ENTITY_GRAPH_REVISION_ACTIVATED_EVENT = "ontology.entity_graph.revision_activated"

DEFAULT_IDENTITY_NAMESPACES: tuple[dict[str, Any], ...] = (
    {
        "name": "doi",
        "display_name": "DOI",
        "description": "Digital Object Identifier for publications and datasets.",
        "value_kind": "string",
        "aliases": ("doi", "digital_object_identifier"),
    },
    {
        "name": "orcid",
        "display_name": "ORCID",
        "description": "ORCID researcher identifier.",
        "value_kind": "string",
        "aliases": ("orcid", "orcid_id", "orcid_identifier"),
    },
    {
        "name": "nct_id",
        "display_name": "ClinicalTrials.gov NCT ID",
        "description": "Clinical trial registry identifier in the NCT namespace.",
        "value_kind": "string",
        "aliases": ("nct_id", "nct", "clinical_trial_id", "trial_registration_id"),
    },
    {
        "name": "ror_id",
        "display_name": "ROR ID",
        "description": "Research Organization Registry identifier.",
        "value_kind": "string",
        "aliases": ("ror_id", "ror", "research_organization_registry_id"),
    },
    {
        "name": "wikidata_qid",
        "display_name": "Wikidata QID",
        "description": "Wikidata entity identifier.",
        "value_kind": "string",
        "aliases": ("wikidata_qid", "wikidata", "qid"),
    },
    {
        "name": "pmid",
        "display_name": "PubMed ID",
        "description": "PubMed publication identifier.",
        "value_kind": "string",
        "aliases": ("pmid", "pubmed_id"),
    },
    {
        "name": "openalex_work_id",
        "display_name": "OpenAlex Work ID",
        "description": "OpenAlex work identifier.",
        "value_kind": "string",
        "aliases": (
            "openalex_work_id",
            "openalex_id",
            "work_id",
            "openalex_work",
            "openalex_works",
        ),
    },
    {
        "name": "openalex_author_id",
        "display_name": "OpenAlex Author ID",
        "description": "OpenAlex author identifier.",
        "value_kind": "string",
        "aliases": ("openalex_author_id", "openalex_author", "openalex_authors"),
    },
    {
        "name": "openalex_institution_id",
        "display_name": "OpenAlex Institution ID",
        "description": "OpenAlex institution identifier.",
        "value_kind": "string",
        "aliases": ("openalex_institution_id", "openalex_institution", "openalex_institutions"),
    },
    {
        "name": "fda_application_number",
        "display_name": "FDA Application Number",
        "description": "FDA NDA, ANDA, or BLA application identifier.",
        "value_kind": "string",
        "aliases": ("fda_application_number", "application_number", "nda", "anda", "bla"),
    },
    {
        "name": "fda_set_id",
        "display_name": "FDA SPL Set ID",
        "description": "FDA structured product labeling set identifier.",
        "value_kind": "string",
        "aliases": ("fda_set_id", "spl_set_id", "set_id"),
    },
    {
        "name": "fda_recall_number",
        "display_name": "FDA Recall Number",
        "description": "Authoritative recall identifier assigned by the FDA.",
        "value_kind": "string",
        "aliases": ("fda_recall_number", "recall_number"),
    },
    {
        "name": "state_license_number",
        "display_name": "State License Number",
        "description": "License identifier scoped to the issuing state authority.",
        "value_kind": "string",
        "aliases": ("state_license_number", "license_number"),
    },
    {
        "name": "epa_frs_id",
        "display_name": "EPA FRS Registry ID",
        "description": "Facility Registry Service identifier assigned by the EPA.",
        "value_kind": "string",
        "aliases": ("epa_frs_id", "frs_id", "registry_id"),
    },
    {
        "name": "fsis_establishment_number",
        "display_name": "FSIS Establishment Number",
        "description": "Establishment identifier assigned by USDA FSIS.",
        "value_kind": "string",
        "aliases": ("fsis_establishment_number", "establishment_number"),
    },
    {
        "name": "url",
        "display_name": "URL",
        "description": "Canonical URL identifier for web-native assets.",
        "value_kind": "url",
        "aliases": ("url", "canonical_url", "article_url"),
    },
    {
        "name": "phone",
        "display_name": "Phone number",
        "description": "Telephone number, normalized to E.164 with extensions removed.",
        "value_kind": "string",
        "aliases": (
            "phone",
            "phone_number",
            "telephone",
            "telephone_number",
            "mobile",
            "mobile_phone",
            "mobile_number",
            "cell",
            "cell_phone",
            "cell_number",
        ),
    },
)

DEFAULT_HARD_NAMESPACES_BY_TYPE: dict[str, tuple[str, ...]] = {
    "person": ("orcid",),
    "author": ("orcid", "openalex_author_id"),
    "publication": ("doi", "pmid", "openalex_work_id"),
    "clinical_trial": ("nct_id",),
    "organization": ("ror_id", "wikidata_qid"),
    "institution": ("ror_id", "wikidata_qid"),
    "regulatory_label": ("fda_set_id", "fda_application_number"),
    "wikidata_entity": ("wikidata_qid",),
    "news_article": ("url",),
}

DEFAULT_WEAK_NAMESPACES_BY_TYPE: dict[str, tuple[str, ...]] = {
    "person": ("wikidata_qid",),
    "publication": ("wikidata_qid",),
    "organization": ("wikidata_qid",),
    "institution": ("wikidata_qid",),
    "clinical_trial": ("wikidata_qid",),
}

DEFAULT_SHARED_IDENTIFIER_UNSAFE_ENTITY_TYPES: frozenset[str] = frozenset(
    {
        "adverse_event_report",
        "authorship",
        "coauthorship_edge",
        "clinical_trial_outcome",
        "clinical_trial_site",
        "clinical_trial_sponsor",
        "drug_safety_signal",
        "regulatory_label",
        "regulatory_submission",
    }
)
DEFAULT_DETERMINISTIC_ONLY_ENTITY_TYPES: frozenset[str] = frozenset({"author", "person"})
DEFAULT_DISABLED_ENTITY_TYPES: frozenset[str] = frozenset(
    {
        "derived_trial_evidence_record",
        *DEFAULT_SHARED_IDENTIFIER_UNSAFE_ENTITY_TYPES,
    }
)
DEFAULT_CANDIDATE_STORAGE_POLICY: dict[str, Any] = {
    "mode": "aggregate_first",
    "persist_actions": [
        RESOLUTION_CANDIDATE_REVIEW,
    ],
    "retain_actions": [
        RESOLUTION_CANDIDATE_REVIEW,
    ],
    "persist_review_samples": True,
}
DEFAULT_CLUSTER_VALIDATION_POLICY: dict[str, Any] = {
    "person_probabilistic_auto_merge": False,
    "require_no_hard_identifier_conflicts": True,
}

IDENTIFIER_ROLE_ENTITY_UNIQUE = "entity_unique"
IDENTIFIER_ROLE_GROUPING_KEY = "grouping_key"
IDENTIFIER_ROLE_COMPOSITE_COMPONENT = "composite_component"
IDENTIFIER_ROLE_WEAK_SIGNAL = "weak_signal"
IDENTIFIER_ROLE_FORBIDDEN_AUTO_MERGE = "forbidden_for_auto_merge"
IDENTIFIER_ROLES: tuple[str, ...] = (
    IDENTIFIER_ROLE_ENTITY_UNIQUE,
    IDENTIFIER_ROLE_GROUPING_KEY,
    IDENTIFIER_ROLE_COMPOSITE_COMPONENT,
    IDENTIFIER_ROLE_WEAK_SIGNAL,
    IDENTIFIER_ROLE_FORBIDDEN_AUTO_MERGE,
)
IDENTIFIER_CONFLICT_SCOPE_SOURCE_ASSET = "source_asset"
IDENTIFIER_CONFLICT_SCOPES: tuple[str, ...] = (IDENTIFIER_CONFLICT_SCOPE_SOURCE_ASSET,)
COMPOSITE_KEY_ROLE_ENTITY_UNIQUE = "entity_unique"
COMPOSITE_KEY_ROLES: tuple[str, ...] = (COMPOSITE_KEY_ROLE_ENTITY_UNIQUE,)
# Source-asset scope keys an entity within a single source (the default); project
# scope keys it across every source in the project, so the same business key in
# two different tables collapses to one entity.
COMPOSITE_KEY_SCOPE_SOURCE_ASSET = "source_asset"
COMPOSITE_KEY_SCOPE_PROJECT = "project"
COMPOSITE_KEY_SCOPES: tuple[str, ...] = (
    COMPOSITE_KEY_SCOPE_SOURCE_ASSET,
    COMPOSITE_KEY_SCOPE_PROJECT,
)
COMPOSITE_KEY_COMPONENT_KINDS: tuple[str, ...] = (
    "identifier",
    "property",
    "source_locator",
    "source_asset_kind",
    "source_asset_id",
    "source_materialization_id",
    "related_entity",
)
#: Keys an operator or agent declares by hand. Each key costs one scan of the
#: entity type per resolution pass, so this stays small.
MAX_COMPOSITE_KEYS_PER_CONTRACT = 16
#: Keys compiled from tabular mappings. The source-defined contract of an entity
#: type holds one key per mapping that targets it (each is scoped to its own
#: mapping, and its scan uses the indexed per-mapping source identity key), so
#: the count follows the number of mappings and not what anyone declared. An
#: entity type fed by one table per instrument, station or feed reaches dozens.
MAX_SOURCE_DEFINED_COMPOSITE_KEYS_PER_CONTRACT = 256
#: Each one reads the project's links of a type, again after every refresh.
MAX_RELATED_ENTITY_KEYS_PER_CONTRACT = 4
MAX_COMPOSITE_KEY_COMPONENTS = 8
MAX_COMPOSITE_KEY_PATH_DEPTH = 8
MAX_COMPOSITE_KEY_PATH_SEGMENT_LENGTH = 128


class IdentityResolutionError(ValueError):
    """Base error for contract-backed identity resolution."""


class InvalidIdentityNamespaceError(IdentityResolutionError):
    """Raised when a namespace or claim value is invalid."""


class InvalidResolutionContractError(IdentityResolutionError):
    """Raised when an entity-resolution contract is internally inconsistent."""


class StaleRevisionEvidenceError(IdentityResolutionError):
    """Raised when revision activation finds revoked hard-identifier evidence."""


class AdjudicatorFailedError(IdentityResolutionError):
    """The configured adjudicator hard-failed mid-run; the run HOLDS.

    Raised when the served M3 endpoint fails wholesale, or the LLM judge fails
    enough consecutive calls to indicate provider quota exhaustion. Holding
    (failing the run with this error) is deliberate: silently degrading tens of
    thousands of pairs to a slower/quota-burning fallback, or persisting
    insufficient_context junk for every pair, is never what the operator wants.
    The run is safely re-runnable once serving/quota is restored."""


class ResolutionRunCancelled(IdentityResolutionError):
    """Raised by a cooperative cancel check to abort a resolution run.

    An operator flipped the run's status to ``cancelling`` (or ``cancelled``);
    the pipeline unwinds, its transaction rolls back (discarding partial
    candidates/decisions exactly like a failure), and the run persists as
    ``cancelled``.
    """


@dataclass(frozen=True)
class ExtractedIdentifier:
    namespace_name: str
    raw_value: str
    normalized_value: str
    source_path: str
    source: str = "entity.properties"


@dataclass(frozen=True)
class ResolutionRunResult:
    run: EntityResolutionRun
    candidates: list[EntityResolutionCandidate]
    graph_revision: EntityGraphRevision | None
    frontier_entity_ids: set[uuid.UUID] = field(default_factory=set)


@dataclass(frozen=True)
class CandidateBuildResult:
    candidates: list[EntityResolutionCandidate]
    stats: dict[str, Any]


def _normalize_key(value: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", value.strip().lower()).strip("_")
