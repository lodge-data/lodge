"""Rebuild one entity's fields from its inputs and compare them with the live row.

Inputs are the entity's source contributions (rows projected onto it), its
ledger rows (creation, profile edits, action writes) and, for a survivor, the
fold provenance recorded by activation. Each check returns mismatches whose
values are already digests.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from backend.core.ontology.registry.mention_fold import (
    Mention,
    fold_context,
    fold_properties,
    mention_document,
    naive_utc,
)
from backend.modules.ontology.entity_ledger.fold import (
    LedgerRow,
    fold_action_writeback,
    fold_user_overrides,
)
from backend.modules.ontology.entity_ledger.kinds import SCOPE_CREATE
from backend.modules.ontology.entity_ledger.mentions import create_mention
from backend.modules.ontology.rebuild_compare.report import (
    DIFFERENT,
    MISSING_IN_LIVE,
    MISSING_IN_REBUILD,
    ORIGIN_CONTRIBUTIONS,
    ORIGIN_CREATED,
    ORIGIN_UNVERIFIABLE,
    PROTECTED_LABEL,
    STALE_FOLD,
    UNEXPLAINED,
    Digester,
    Mismatch,
)

DOCUMENT_KIND = "document"


@dataclass(frozen=True)
class SourceMention:
    id: UUID
    created_at: datetime
    evidence_text: str | None
    entity_name: str
    source_asset_kind: str
    source_asset_id: UUID
    entity_properties: Mapping[str, Any]


@dataclass
class EntityInputs:
    id: UUID
    canonical_name: str
    aliases: list[str]
    properties: dict[str, Any]
    mention_count: int
    source_documents: list[str]
    context_summary: str
    fold_provenance: dict[str, Any]
    user_overrides: dict[str, Any]
    action_writeback: dict[str, Any]
    #: Provenance entries (by key prefix) whose stored value still matches the
    #: hash recorded at fold time, computed by the database.
    held_properties: set[str] = field(default_factory=set)
    held_override_properties: set[str] = field(default_factory=set)
    held_override_summary: bool = False
    held_action_properties: set[str] = field(default_factory=set)
    held_action_provenance: set[str] = field(default_factory=set)
    protected_properties: set[str] = field(default_factory=set)
    ledger: list[LedgerRow] = field(default_factory=list)
    mentions: list[SourceMention] = field(default_factory=list)
    members: set[UUID] = field(default_factory=set)
    existing_fold_members: set[UUID] = field(default_factory=set)


def origin_of(inputs: EntityInputs) -> str:
    if inputs.mentions:
        return ORIGIN_CONTRIBUTIONS
    if any(row.write_scope == SCOPE_CREATE for row in inputs.ledger):
        return ORIGIN_CREATED
    return ORIGIN_UNVERIFIABLE


def _label(name: str, protected: set[str]) -> str:
    return PROTECTED_LABEL if name in protected else name


def _diff_maps(
    entity_id: UUID,
    prefix: str,
    live: Mapping[str, Any],
    rebuilt: Mapping[str, Any],
    digest: Digester,
    protected: set[str],
) -> list[Mismatch]:
    found: list[Mismatch] = []
    for name in sorted(set(live) | set(rebuilt)):
        label = f"{prefix}.{_label(name, protected)}"
        if name not in rebuilt:
            found.append(Mismatch(entity_id, label, MISSING_IN_REBUILD, digest(live[name])))
        elif name not in live:
            found.append(Mismatch(entity_id, label, MISSING_IN_LIVE, None, digest(rebuilt[name])))
        elif live[name] != rebuilt[name]:
            found.append(
                Mismatch(entity_id, label, DIFFERENT, digest(live[name]), digest(rebuilt[name]))
            )
    return found


def _own_overrides(inputs: EntityInputs) -> dict[str, Any]:
    """Live ``user_overrides`` without the edits activation folded in from members."""

    overrides = {k: v for k, v in inputs.user_overrides.items() if k != "properties"}
    if inputs.held_override_summary:
        overrides.pop("summary", None)
    properties = {
        k: v
        for k, v in dict(inputs.user_overrides.get("properties") or {}).items()
        if k not in inputs.held_override_properties
    }
    if properties:
        overrides["properties"] = properties
    return overrides


def _own_actions(inputs: EntityInputs) -> dict[str, Any]:
    properties = {
        k: v
        for k, v in dict(inputs.action_writeback.get("properties") or {}).items()
        if k not in inputs.held_action_properties
    }
    provenance = {
        k: v
        for k, v in dict(inputs.action_writeback.get("provenance") or {}).items()
        if k not in inputs.held_action_provenance
    }
    if not properties and not provenance:
        return {}
    return {"properties": properties, "provenance": provenance}


def compare_layers(inputs: EntityInputs, digest: Digester) -> list[Mismatch]:
    """``user_overrides`` and ``action_writeback`` against the ledger."""

    rebuilt_overrides = fold_user_overrides(inputs.ledger)
    rebuilt_actions = fold_action_writeback(inputs.ledger)
    live_overrides = _own_overrides(inputs)
    live_actions = _own_actions(inputs)
    protected = inputs.protected_properties
    found = _diff_maps(
        inputs.id,
        "user_overrides",
        {k: v for k, v in live_overrides.items() if k != "properties"},
        {k: v for k, v in rebuilt_overrides.items() if k != "properties"},
        digest,
        protected,
    )
    found += _diff_maps(
        inputs.id,
        "user_overrides.properties",
        dict(live_overrides.get("properties") or {}),
        dict(rebuilt_overrides.get("properties") or {}),
        digest,
        protected,
    )
    for part in ("properties", "provenance"):
        found += _diff_maps(
            inputs.id,
            f"action_writeback.{part}",
            dict(live_actions.get(part) or {}),
            dict(rebuilt_actions.get(part) or {}),
            digest,
            protected,
        )
    return found


def _shadowed(properties: Mapping[str, Any]) -> set[str]:
    shadows = properties.get("_native_shadows")
    return {str(name) for name in shadows} if isinstance(shadows, list) else set()


def compare_base(inputs: EntityInputs, origin: str, digest: Digester) -> list[Mismatch]:
    """Aliases, source documents, mention count and properties against the inputs."""

    created = [row for row in inputs.ledger if row.write_scope == SCOPE_CREATE]
    create_payload = dict(created[0].payload) if created else {}
    overrides = fold_user_overrides(inputs.ledger)
    actions = fold_action_writeback(inputs.ledger)
    found: list[Mismatch] = []

    names = {m.entity_name for m in inputs.mentions}
    documents = {
        str(m.source_asset_id) for m in inputs.mentions if m.source_asset_kind == DOCUMENT_KIND
    }
    undocumented = sum(1 for m in inputs.mentions if m.source_asset_kind != DOCUMENT_KIND)
    if create_payload:
        names.add(str(create_payload.get("name") or ""))
        if create_payload.get("source_document_id"):
            documents.add(str(create_payload["source_document_id"]))
        else:
            undocumented += 1
    display = overrides.get("display_name")
    if display:
        names.add(display)
    names.discard("")

    tracked_aliases = {
        key[len("alias:") :] for key in inputs.fold_provenance if key.startswith("alias:")
    }
    live_aliases = set(inputs.aliases) - tracked_aliases
    override_aliases = overrides.get("aliases")
    if isinstance(override_aliases, list):
        wanted = set(override_aliases)
        if not wanted <= live_aliases or not live_aliases <= wanted | names:
            found.append(
                Mismatch(
                    inputs.id,
                    "aliases",
                    DIFFERENT,
                    digest(sorted(live_aliases)),
                    digest(sorted(wanted)),
                )
            )
    elif live_aliases != names:
        found.append(
            Mismatch(
                inputs.id, "aliases", DIFFERENT, digest(sorted(live_aliases)), digest(sorted(names))
            )
        )

    allowed_names = {n[:512] for n in names}
    if inputs.canonical_name not in allowed_names:
        found.append(
            Mismatch(inputs.id, "canonical_name", UNEXPLAINED, digest(inputs.canonical_name))
        )
    if set(inputs.source_documents) != documents:
        found.append(
            Mismatch(
                inputs.id,
                "source_documents",
                DIFFERENT,
                digest(sorted(inputs.source_documents)),
                digest(sorted(documents)),
            )
        )
    expected_count = len(documents) + undocumented
    if inputs.mention_count != expected_count:
        found.append(
            Mismatch(
                inputs.id,
                "mention_count",
                DIFFERENT,
                digest(inputs.mention_count),
                digest(expected_count),
            )
        )
    found += _compare_properties(inputs, overrides, actions, digest)
    return found


def fold_mentions(inputs: EntityInputs) -> list[Mention]:
    """The entity's mentions, in the form the live merge folds them."""

    mentions = [
        Mention(
            order=(naive_utc(m.created_at), str(m.id)),
            properties=dict(m.entity_properties),
            context=m.evidence_text or "",
            document=mention_document(m.source_asset_kind, m.source_asset_id),
        )
        for m in inputs.mentions
    ]
    created = create_mention(inputs.id, inputs.ledger)
    return [*mentions, created] if created else mentions


def _compare_properties(
    inputs: EntityInputs,
    overrides: Mapping[str, Any],
    actions: Mapping[str, Any],
    digest: Digester,
) -> list[Mismatch]:
    """Properties and context, exactly: the earliest mention wins, then the overlays."""

    protected = inputs.protected_properties
    mentions = fold_mentions(inputs)
    expected = fold_properties(mentions)
    expected.update(dict(actions.get("properties") or {}))
    expected.update(dict(overrides.get("properties") or {}))
    shadowed = _shadowed(inputs.properties)
    live = {
        k: v
        for k, v in inputs.properties.items()
        if k not in inputs.held_properties and not k.startswith("_")
    }
    found: list[Mismatch] = []
    for name in sorted(set(live) | set(expected)):
        if name in protected or name in shadowed or name.startswith("_"):
            continue
        label = f"properties.{_label(name, protected)}"
        if name not in expected:
            found.append(Mismatch(inputs.id, label, UNEXPLAINED, digest(live[name])))
        elif name not in live:
            found.append(Mismatch(inputs.id, label, MISSING_IN_LIVE, None, digest(expected[name])))
        elif live[name] != expected[name]:
            found.append(
                Mismatch(inputs.id, label, DIFFERENT, digest(live[name]), digest(expected[name]))
            )
    # A person's summary replaces the context (apply_entity_patch).
    context = overrides.get("summary", fold_context(mentions))
    if inputs.context_summary != context:
        found.append(
            Mismatch(
                inputs.id,
                "context_summary",
                DIFFERENT,
                digest(inputs.context_summary),
                digest(context),
            )
        )
    return found


def compare_fold(inputs: EntityInputs, digest: Digester) -> list[Mismatch]:
    """Every fold entry names a member the survivor still has (or one that was purged)."""

    found: list[Mismatch] = []
    for key, entry in sorted(inputs.fold_provenance.items()):
        # Only the entry kind is printed: the rest of the key can name a protected property.
        label = f"fold_provenance.{key.split(':', 1)[0]}"
        try:
            member = UUID(str(entry[0]))
        except (TypeError, ValueError, IndexError):
            found.append(Mismatch(inputs.id, label, UNEXPLAINED))
            continue
        if member not in inputs.members and member in inputs.existing_fold_members:
            found.append(
                Mismatch(
                    inputs.id,
                    label,
                    STALE_FOLD,
                    digest(str(member)),
                )
            )
    return found
