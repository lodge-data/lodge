"""Typed request shapes for resolution contract configuration.

These give generated clients the documented keys of each config object.
Every model allows extra keys and is dumped with ``exclude_unset``, so a
stored contract read back and sent unchanged round-trips exactly; the
authoritative validation stays in the identity-resolution service.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool

BlockingRule = Literal[
    "canonical_name_normalized",
    "weak_identifier",
    "name_trigram",
    "name_abbreviation",
    "embedding_ann",
]


class _ConfigModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    def as_stored(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class ResolutionBlockingConfig(_ConfigModel):
    """How candidate pairs are generated before they are adjudicated."""

    blocking_rules: Optional[list[BlockingRule]] = Field(
        default=None,
        description=(
            "Candidate lanes. canonical_name_normalized pairs identical normalized names; "
            "weak_identifier pairs shared weak identifiers; name_trigram pairs each entity "
            "with up to name_trigram_top_k names at or above name_trigram_threshold pg_trgm "
            "similarity (fuzzy, no embeddings); name_abbreviation pairs a one-word name with "
            'the full names whose initials, first word or first-word prefix it is ("LM" and '
            "Lena Morrow) for review; embedding_ann pairs nearest neighbours from the "
            "configured embedder. Without embedding_ann or name_trigram, a probabilistic "
            "contract needs allow_sql_only_blocking. When an embedder is configured, "
            "embedding_ann is added automatically."
        ),
    )
    allow_sql_only_blocking: Optional[StrictBool] = Field(
        default=None,
        description="Accept exact-name and weak-identifier blocking only.",
    )
    name_trigram_threshold: Optional[float] = Field(
        default=None,
        ge=0.2,
        le=1.0,
        description="Similarity floor for name_trigram. Default 0.5.",
    )
    name_trigram_top_k: Optional[int] = Field(
        default=None,
        ge=1,
        le=50,
        description="Most similar names kept per entity by name_trigram. Default 5.",
    )
    name_trigram_batch_size: Optional[int] = Field(
        default=None,
        ge=100,
        le=20_000,
        description=(
            "Entities searched per name_trigram batch (one checkpoint each). Default 2,000."
        ),
    )
    name_abbreviation_top_k: Optional[int] = Field(
        default=None,
        ge=1,
        le=50,
        description="Full names kept per one-word name by name_abbreviation. Default 5.",
    )
    max_block_size: Optional[int] = Field(
        default=None,
        description="Blocks larger than this generate no pairs. Default 200, ceiling 1000.",
    )
    max_candidate_pairs: Optional[int] = Field(
        default=None,
        description="Pairs scored per batch (memory bound, not coverage). Default 100,000.",
    )
    blocking_shards: Optional[int] = Field(default=None, ge=1, le=256)
    embedding_model_version: Optional[str] = Field(
        default=None,
        description="Required with embedding_ann: the encoder version that wrote the embeddings.",
    )
    embedding_top_k: Optional[int] = Field(default=None, ge=1, le=2000)
    embedding_max_distance: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class ResolutionCannotLinkRule(_ConfigModel):
    """A rule that keeps two entities apart, optionally also used as a block."""

    kind: Optional[str] = Field(
        default=None,
        description=(
            "conflicting_hard_identifier (namespaces) or conflicting_property (path). "
            "A conflicting_property rule with blocking true also pairs entities that "
            "share the property value."
        ),
    )
    namespaces: Optional[list[str]] = None
    path: Any = Field(
        default=None,
        description=(
            "Property path for conflicting_property: a dotted string such as "
            '"team" or a list of keys.'
        ),
    )
    normalization: Optional[str] = Field(
        default=None,
        description="text (default), identifier, address, or location_name.",
    )
    blocking: Optional[StrictBool] = None
    required: Optional[StrictBool] = None
    value_aliases: Optional[dict[str, str]] = None


class ResolutionActivationGateConfig(_ConfigModel):
    """Checks that must pass before a run's merges are activated."""

    enabled: Optional[StrictBool] = Field(
        default=None,
        description="Non-disabled contracts cannot turn the gate off.",
    )
    fail_on_candidate_truncation: Optional[StrictBool] = None
    source_definition_required: Optional[StrictBool] = None
    max_hard_identifier_conflicts: Optional[int] = None
    max_divergent_composite_key_blocks: Optional[int] = None
    max_divergent_duplicate_block_size: Optional[int] = None
    max_duplicate_block_size: Optional[int] = None
    max_candidate_pairs_considered: Optional[int] = None


class ResolutionCompositeKeyComponent(_ConfigModel):
    """One value a composite key is built from."""

    kind: Optional[str] = Field(
        default=None,
        description=(
            "identifier: the entity's identifier claim in namespace (normalized value). "
            "property: the entity property at path, trimmed with whitespace collapsed, "
            "compared exactly (case-sensitive). source_locator: the source row locator at "
            "path. source_asset_kind, source_asset_id, source_materialization_id: the "
            "entity's source fields; the last two differ per source, so a key holding one "
            "matches only within one source. related_entity: the one record this entity "
            "links to through relationship_type, so two entities linked to the same record "
            "match however their own values are spelled."
        ),
    )
    namespace: Optional[str] = Field(
        default=None, description="Required for identifier: a registered namespace, e.g. email."
    )
    relationship_type: Optional[str] = Field(
        default=None,
        description=(
            "Required for related_entity: the type of the relationship from this entity to "
            "the record it is compared by. An entity linked to no record, or to several "
            "different ones, is left out of the key."
        ),
    )
    path: Any = Field(
        default=None,
        description=(
            "Required for property and source_locator: a dotted string such as "
            '"full_name" or a list of keys such as ["address", "postal_code"].'
        ),
    )
    allow_blank: Optional[StrictBool] = Field(
        default=None,
        description=(
            "property/source_locator only: a present but blank value matches other "
            "blanks instead of excluding the entity from the key."
        ),
    )


class ResolutionCompositeKey(_ConfigModel):
    """An entity-unique key: entities with equal values on every component merge."""

    name: Optional[str] = Field(
        default=None, description="Unique within the contract. Default composite_key_<n>."
    )
    role: Optional[str] = Field(default=None, description="entity_unique (the only role).")
    scope: Optional[str] = Field(
        default=None,
        description=(
            "project: matches entities across every source, for a business key all "
            "sources share. source_asset: matches only within one source table (Lodge "
            "adds a source_asset_id component), for row IDs that repeat between tables. "
            "Omitted: project, unless a component is source_asset_id, "
            "source_materialization_id or source_locator. Every run reports each key's "
            "reach and warns when per-source keys cannot cross the sources present."
        ),
    )
    components: Optional[list[ResolutionCompositeKeyComponent]] = Field(
        default=None,
        description=(
            "1 to 8 components. A source_asset key needs at least one besides source_asset_id."
        ),
    )
    source: Optional[dict[str, Any]] = Field(
        default=None,
        description=(
            "Set by Lodge on keys compiled from a tabular mapping (kind tabular_mapping); "
            "those keys are recompiled on every materialization. Omit it on keys you "
            "declare: declared keys survive materialization resyncs."
        ),
    )


class ResolutionCompositeKeyConfig(_ConfigModel):
    """Composite identity keys for the entity type."""

    keys: Optional[list[ResolutionCompositeKey]] = Field(
        default=None,
        description=(
            'Example cross-source key: {"keys": [{"name": "email_and_name", '
            '"scope": "project", "components": [{"kind": "identifier", '
            '"namespace": "email"}, {"kind": "property", "path": '
            '"full_name"}]}]}. An update replaces the whole list, so send back the keys '
            "you keep."
        ),
    )


class ResolutionCandidateStoragePolicy(_ConfigModel):
    """Which candidate rows a run persists for later reads."""

    mode: Optional[str] = None
    persist_actions: Optional[list[str]] = Field(
        default=None,
        description="Candidate actions stored as rows (review, auto_merge, cannot_link, ...).",
    )
    retain_actions: Optional[list[str]] = None
    persist_review_samples: Optional[StrictBool] = None
