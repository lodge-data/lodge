"""Entity-record extraction contract: schema and validation.

One extraction call per document produces consolidated entity records —
within-document coreference is the extractor's job, so "Dr. Mark",
"mark", "Dr. M", and "the deponent" arrive as ONE record carrying the
full alias set. Mention contexts are the contrastive training signal for
the blocking encoder; relation assertions feed predicate resolution.

The schema is versioned: any change to the prompt or the response schema
must bump ``ENTITY_RECORD_PROMPT_VERSION`` so dataset snapshots stay
comparable across extraction generations.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

ENTITY_RECORD_PROMPT_VERSION = "er-v11"

ExtractionState = Literal["complete", "partial", "failed"]


def _coerce_string_map(value: Any) -> Any:
    """Serialize non-string map values instead of failing the document.

    Schema-constrained decoding is guidance, not a guarantee: smaller
    models emit natural JSON types (an int year, a nested social-media
    map) where the contract asks for string values. Losing a complete
    extraction over a representable value is the wrong trade.
    """

    # Some models emit attributes as a list of {key, value} objects instead
    # of a map; fold it back to a dict rather than losing the record.
    if isinstance(value, list):
        folded: dict[str, Any] = {}
        for entry in value:
            if isinstance(entry, dict) and "key" in entry:
                folded[str(entry["key"])] = entry.get("value", "")
        value = folded
    if not isinstance(value, dict):
        return value
    return {
        str(k): v if isinstance(v, str) else json.dumps(v, sort_keys=True) for k, v in value.items()
    }


RelationPolarity = Literal["asserted", "negated", "uncertain"]


def roster_record_id(canonical_name: str) -> str:
    """The id a later chunk uses to point back at a roster entity.

    The roster used to list entities by name alone, so a chunk that wanted to
    relate one had no id to cite and invented its own -- 101 relations on the
    archive corpus cited ids like ``existing_yarik_ivanovich_nolenko`` and were
    dropped as unknown endpoints. Those are exactly the cross-chunk relations
    a carried roster exists to enable, so the roster now hands out the id it
    wants back.
    """

    slug = "".join(char if char.isalnum() else "_" for char in canonical_name.lower()).strip("_")
    return f"existing_{slug}" if slug else "existing_unnamed"


def _wrap_scalar_as_list(value: Any) -> Any:
    """One item where a list is declared is a shape slip, not a bad record.

    Three separate fields dropped real extraction output this way before it
    was treated as a class: salient_context arriving as a string, mentions as
    a string, claim objects under the wrong key. Each was fixed alone, and the
    next field failed the same way. The model has never read the schema, so
    the schema tolerates the arity it actually gets.

    Only a lone item is wrapped. A malformed item inside a list still fails,
    because that is a content problem the caller must see.
    """

    if value is None:
        return []
    if isinstance(value, (str, dict)):
        stripped = value.strip() if isinstance(value, str) else value
        return [stripped] if stripped else []
    return value


class RecordMention(BaseModel):
    """One surface occurrence of an entity, with its surrounding context.

    ``extra="ignore"`` across these models is deliberate: schema-constrained
    decoding is guidance, not a guarantee, and different teacher models decorate
    the payload with extra keys. Unknown keys are dropped; known fields are
    still validated strictly.
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    # Teacher models drift on the surface field name (gpt-5.5 emits
    # ``surface_form``, ``text``, or ``mention`` interchangeably); accept every
    # observed variant rather than losing the record - and with it every
    # relation that references it - to a rename. In all variants the OTHER key
    # is ``context``, so these never collide with the context field.
    surface: str = Field(
        default="",
        validation_alias=AliasChoices("surface", "surface_form", "text", "span", "mention"),
        description="The exact text span as it appears.",
    )
    context: str = Field(
        default="",
        validation_alias=AliasChoices("context", "context_window", "sentence"),
        description=(
            "The sentence(s) surrounding the mention, roughly 20-60 words, "
            "copied verbatim from the document."
        ),
    )


class SameAsClaim(BaseModel):
    """One asserted name-identity, with the reason the reader believed it.

    Consolidation used to be invisible: a record arrived with an alias list and
    nothing said which names the model had decided were the same thing, or on
    what basis. A wrong call -- Casimiro GONZALEZ Agudin absorbing Gabino
    GONZALEZ Agudin, two men who share a surname -- was then indistinguishable
    from a correct one, unreviewable, and irreversible: entity rows can be
    merged but never split.

    As a claim it is none of those things. It carries its own evidence, it can
    be judged on its own, and retracting it costs nothing but the claim.
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    name: str = Field(
        default="",
        validation_alias=AliasChoices("name", "alias", "surface", "text"),
        description="The other name form asserted to denote this same entity.",
    )
    basis: str = Field(
        default="",
        validation_alias=AliasChoices("basis", "reason", "evidence", "why"),
        description=(
            "Why the document establishes these are one entity -- the sentence "
            "or pattern that does it, not a restatement of the names."
        ),
    )

    @field_validator("name", "basis", mode="before")
    @classmethod
    def _stringify(cls, value: Any) -> Any:
        if value is None:
            return ""
        return value if isinstance(value, str) else str(value)


class EntityRecord(BaseModel):
    """One real-world entity consolidated from all its in-document mentions."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    record_id: str = Field(
        validation_alias=AliasChoices("record_id", "id", "entity_id"),
        description="Stable per-document id, e.g. 'r1'.",
    )
    canonical_name: str = Field(description="The most complete name form observed in the document.")
    # Teacher models drift on the type key (``type``/``record_type``); accept
    # the variants and default to 'unknown' rather than dropping the record.
    entity_type: str = Field(
        default="unknown",
        validation_alias=AliasChoices("entity_type", "type", "record_type", "record_kind"),
        description="Open-vocabulary type, lowercase snake_case, e.g. 'person'.",
    )
    same_as: list[SameAsClaim] = Field(
        default_factory=list,
        description=(
            "Other names in this document that denote this same entity, each "
            "with the basis for that judgment. Prefer a claim over an alias: a "
            "claim can be reviewed and retracted, an alias cannot."
        ),
    )
    aliases: list[str] = Field(
        default_factory=list,
        description=(
            "Every distinct way this entity is referred to, including "
            "titles, initials, nicknames, and role references like "
            "'the deponent'. Excludes the canonical name."
        ),
    )
    roles: list[str] = Field(
        default_factory=list,
        description="Roles this entity plays in the document, e.g. 'witness'.",
    )
    attributes: dict[str, str] = Field(
        default_factory=dict,
        description="Factual attributes asserted in the document.",
    )

    @field_validator("attributes", mode="before")
    @classmethod
    def _coerce_attribute_values(cls, value: Any) -> Any:
        return _coerce_string_map(value)

    mentions: list[RecordMention] = Field(
        default_factory=list,
        description="Representative mentions with verbatim context windows.",
    )
    salient_context: list[str] = Field(
        default_factory=list,
        description=(
            "Verbatim shared-context cues that anchor this entity to other "
            "documents about the same matter (case numbers, project names, "
            "addresses) — whatever the document itself treats as identifying."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _claims_may_arrive_under_either_key(cls, data: Any) -> Any:
        """Accept {name, basis} objects wherever the model puts them.

        The prompt asks for same_as; models keep emitting the claim objects
        under the older `aliases` key, which is typed list[str] -- so every
        record carrying a claim failed validation and was dropped. Sixty-four
        of sixty-six records in one document went that way.

        Field names are the model's to get wrong. Losing an entity over which
        key it chose is not a validation win, and the two fields mean the same
        thing: other names for this record.
        """

        if not isinstance(data, dict):
            return data
        aliases = data.get("aliases")
        if not isinstance(aliases, list):
            return data
        objects = [a for a in aliases if isinstance(a, dict)]
        if not objects:
            return data
        data = dict(data)
        data["aliases"] = [a for a in aliases if not isinstance(a, dict)]
        existing = data.get("same_as")
        data["same_as"] = [*(existing if isinstance(existing, list) else []), *objects]
        return data

    @field_validator(
        "same_as",
        "aliases",
        "roles",
        "mentions",
        "salient_context",
        "relations",
        mode="before",
    )
    @classmethod
    def _a_lone_item_is_still_a_list(cls, value: Any) -> Any:
        return _wrap_scalar_as_list(value)

    @field_validator("same_as", mode="before")
    @classmethod
    def _accept_bare_names(cls, value: Any) -> Any:
        """A plain name is still a claim -- just one with no stated basis.

        Distilled students trained on the alias-only shape keep emitting it,
        and dropping their output while they are retrained would lose real
        coreference judgment. An unstated basis is visible as unstated, which
        is what makes it reviewable.
        """

        if not isinstance(value, list):
            return value
        return [{"name": item} if isinstance(item, str) else item for item in value]

    relations: list[RecordRelation] = Field(
        default_factory=list,
        description=(
            "Leave empty: relations belong at the document level. Tolerated "
            "here because models occasionally nest them; the harness lifts "
            "them out."
        ),
    )


class RecordRelation(BaseModel):
    """A relationship asserted in the document between two records."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    # Teacher models drift on endpoint field names (gpt-5.5 emits plain
    # ``subject``/``object``); accept the common variants rather than losing
    # the document's whole extraction to a rename.
    subject_record_id: str = Field(
        default="",
        validation_alias=AliasChoices(
            "subject_record_id", "subject", "subject_id", "from_record_id"
        ),
    )
    predicate: str = Field(
        description=(
            "The relationship as asserted, lowercase snake_case open "
            "vocabulary, e.g. 'employed_by', 'testified_against'."
        )
    )
    object_record_id: str = Field(
        default="",
        validation_alias=AliasChoices("object_record_id", "object", "object_id", "to_record_id"),
    )
    polarity: RelationPolarity = "asserted"
    qualifiers: dict[str, str] = Field(
        default_factory=dict,
        description="Time spans, roles, amounts — as stated in the document.",
    )

    @field_validator("polarity", mode="before")
    @classmethod
    def _normalize_polarity(cls, value: Any) -> Any:
        """Map teacher-model polarity synonyms onto the categorical values.

        gpt-5.5 emits "affirmed"; losing an otherwise-valid relation over a
        polarity synonym is the wrong trade. Unrecognized values downgrade to
        "uncertain" (the safe categorical) instead of failing the item.
        """

        if not isinstance(value, str):
            return value
        normalized = value.strip().lower()
        synonyms = {
            "asserted": "asserted",
            "affirmed": "asserted",
            "affirmative": "asserted",
            "positive": "asserted",
            "present": "asserted",
            "stated": "asserted",
            "true": "asserted",
            "yes": "asserted",
            "negated": "negated",
            "denied": "negated",
            "denial": "negated",
            "negative": "negated",
            "absent": "negated",
            "false": "negated",
            "no": "negated",
            "uncertain": "uncertain",
            "unknown": "uncertain",
            "unclear": "uncertain",
            "possible": "uncertain",
            "speculative": "uncertain",
            "hedged": "uncertain",
        }
        return synonyms.get(normalized, "uncertain")

    @field_validator("qualifiers", mode="before")
    @classmethod
    def _coerce_qualifier_values(cls, value: Any) -> Any:
        return _coerce_string_map(value)

    evidence_context: str = Field(
        default="",
        description="The sentence(s) asserting the relation, verbatim.",
    )


class DocumentExtraction(BaseModel):
    """The full extraction result for one document."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    document_id: str
    extraction_state: ExtractionState = "complete"
    records: list[EntityRecord] = Field(default_factory=list)
    relations: list[RecordRelation] = Field(default_factory=list)
    notes: str = Field(
        default="",
        validation_alias=AliasChoices("notes", "extraction_note", "note"),
        description="Categorical caveats only, e.g. 'truncated input'.",
    )
    extractor: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Provenance stamped by the harness, not the model: provider, model, prompt_version."
        ),
    )
    # Items the model emitted that failed validation, kept verbatim (with the
    # first validation error as ``reason``). Dropped output is still pipeline
    # data: callers park these as raw observations so they can be re-parsed
    # later without paying for a new extraction.
    unparsed_records: list[dict[str, Any]] = Field(default_factory=list)
    unparsed_relations: list[dict[str, Any]] = Field(default_factory=list)
    # Exact teacher interactions used to produce this extraction. These are
    # persisted to object storage by the live document resolver before any
    # ontology writes commit, so M1 distillation can replay the precise
    # rendered messages and outputs rather than reverse-engineering them from
    # the normalized graph. Kept out of the response schema and assistant
    # payload: this is harness provenance, never model-authored output.
    teacher_traces: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _lift_record_level_relations(self) -> "DocumentExtraction":
        """Models sometimes nest relations inside records; lift them out.

        A nested relation missing its subject defaults to the carrying
        record — that is the only reading that makes a nested placement
        meaningful. Rejecting the whole document over placement wastes a
        paid teacher extraction.
        """

        for record in self.records:
            if not record.relations:
                continue
            for relation in record.relations:
                if not relation.subject_record_id:
                    relation = relation.model_copy(update={"subject_record_id": record.record_id})
                self.relations.append(relation)
            record.relations = []
        return self

    def relation_endpoint_ids_valid(self, roster_record_ids: frozenset[str] = frozenset()) -> bool:
        record_ids = {record.record_id for record in self.records} | roster_record_ids
        return all(
            relation.subject_record_id in record_ids and relation.object_record_id in record_ids
            for relation in self.relations
        )


_RESPONSE_ONLY_FIELDS = ("records", "relations", "extraction_state", "notes")


def entity_record_response_schema(
    *, type_scope: dict[str, list[dict[str, Any]]] | None = None
) -> dict[str, Any]:
    """JSON schema for the model response (no provenance/document fields)."""

    schema = DocumentExtraction.model_json_schema()
    for scope_key, definition, field in (
        ("entity_types", "EntityRecord", "entity_type"),
        ("relationship_types", "RecordRelation", "predicate"),
    ):
        definitions = (type_scope or {}).get(scope_key)
        if definitions is not None:
            declared = schema["$defs"][definition]
            declared["properties"][field]["enum"] = [item["name"] for item in definitions]
            declared["properties"][field].pop("default", None)
            if field not in declared.setdefault("required", []):
                declared["required"].append(field)
    properties = {
        name: value for name, value in schema["properties"].items() if name in _RESPONSE_ONLY_FIELDS
    }
    return {
        "type": "object",
        "properties": properties,
        "required": list(_RESPONSE_ONLY_FIELDS),
        "additionalProperties": False,
        "$defs": schema.get("$defs", {}),
    }


__all__ = [
    "ENTITY_RECORD_PROMPT_VERSION",
    "ExtractionState",
    "RelationPolarity",
    "DocumentExtraction",
    "EntityRecord",
    "RecordMention",
    "RecordRelation",
    "entity_record_response_schema",
]
