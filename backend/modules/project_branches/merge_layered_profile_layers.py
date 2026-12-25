"""After the flip, every merged profile's edit layers equal the merged ledger.

A profile is a read model; its two authored layers, ``user_overrides`` (human
edits) and ``action_writeback`` (governed operation writes), are a copy of the
entity's edit ledger (``entity_ledger.fold``). The ledger merges row by row,
so after the flip it holds every edit Main and the branch made.

A profile the branch built for a Main record (a foreign profile), or carried
on a working copy, copied those layers when the branch built it. If Main
edited the record afterwards, the promoted copy no longer equals the ledger
and would hide Main's edit for good: a rebuild keeps an existing profile's
layers (``materialize_entity_profile``). This step folds the merged ledger for
each such entity and, only where the layers differ, writes the fold and
rebuilds the profile in place. Where they agree (the usual case) the branch's
row is left exactly as the branch read it.

Values a resolution survivor holds from its merged members are recorded in
``Entity.fold_provenance`` (``profile:summary``, ``profile:override:<name>``,
``profile:action:<name>``, ``profile:actionprov:<name>``, each with the md5 of
the held value). They are not in the survivor's own ledger, so they are kept
as they are, the same exclusion ``rebuild_compare.rebuild.compare_layers``
makes. A value the ledger has no row for at all is kept too: this step only
ever replaces a copied value with the ledger's, it never drops one.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.entity_ledger.store import ledger_layers, load_ledger_rows
from backend.modules.ontology.entity_profiles.service import materialize_entity_profile
from backend.modules.project_branches.merge_layered_foreign import registry_target_batches
from backend.modules.project_branches.merge_layered_plan import (
    BATCH_SIZE,
    fact_columns,
    uuid_array,
)
from backend.modules.project_branches.merge_layered_progress import StatementDone, ignore

_HELD = f"""
SELECT p.entity_id,
  coalesce(md5((p.user_overrides -> 'summary')::text)
             = e.fold_provenance -> 'profile:summary' ->> 1, false) AS summary,
  ARRAY(SELECT substr(f.key, 18) FROM jsonb_each(coalesce(e.fold_provenance, '{{}}'::jsonb)) f
        WHERE f.key LIKE 'profile:override:%'
          AND md5((p.user_overrides -> 'properties' -> substr(f.key, 18))::text) = f.value ->> 1
       ) AS override_properties,
  ARRAY(SELECT substr(f.key, 16) FROM jsonb_each(coalesce(e.fold_provenance, '{{}}'::jsonb)) f
        WHERE f.key LIKE 'profile:action:%'
          AND md5((p.action_writeback -> 'properties' -> substr(f.key, 16))::text) = f.value ->> 1
       ) AS action_properties,
  ARRAY(SELECT substr(f.key, 20) FROM jsonb_each(coalesce(e.fold_provenance, '{{}}'::jsonb)) f
        WHERE f.key LIKE 'profile:actionprov:%'
          AND md5((p.action_writeback -> 'provenance' -> substr(f.key, 20))::text) = f.value ->> 1
       ) AS action_provenance
FROM entity_profiles p JOIN entities e ON e.id = p.entity_id
WHERE {main_owned_sql("p", table="entity_profiles")}
  AND {main_owned_sql("e", table="entities")}
  AND p.entity_id = ANY(:ids)
"""


@dataclass(frozen=True)
class Held:
    """What a profile holds from resolution members rather than its own ledger."""

    summary: bool = False
    override_properties: frozenset[str] = frozenset()
    action_properties: frozenset[str] = frozenset()
    action_provenance: frozenset[str] = frozenset()


def _held(session: Session, entity_ids: list[uuid.UUID]) -> dict[uuid.UUID, Held]:
    rows = session.execute(text(_HELD).bindparams(uuid_array("ids")), {"ids": entity_ids})
    return {
        row.entity_id: Held(
            summary=bool(row.summary),
            override_properties=frozenset(row.override_properties or ()),
            action_properties=frozenset(row.action_properties or ()),
            action_provenance=frozenset(row.action_provenance or ()),
        )
        for row in rows
    }


def _layer(
    live: Mapping[str, Any], folded: Mapping[str, Any], held: frozenset[str]
) -> dict[str, Any]:
    """``folded`` wins; a held value, and a value the ledger has no row for, stay as live."""

    return {
        **live,
        **folded,
        **{name: live[name] for name in held if name in live},
    }


def merged_overrides(
    live: Mapping[str, Any], folded: Mapping[str, Any], held: Held
) -> dict[str, Any]:
    """The ledger's overrides over the live ones, keeping what members hold."""

    overrides = _layer(
        {key: value for key, value in live.items() if key != "properties"},
        {key: value for key, value in folded.items() if key != "properties"},
        frozenset({"summary"}) if held.summary else frozenset(),
    )
    properties = _layer(
        dict(live.get("properties") or {}),
        dict(folded.get("properties") or {}),
        held.override_properties,
    )
    if properties or "properties" in live:
        overrides["properties"] = properties
    return overrides


def merged_actions(
    live: Mapping[str, Any], folded: Mapping[str, Any], held: Held
) -> dict[str, Any]:
    """The ledger's operation writes over the live ones, keeping what members hold."""

    properties = _layer(
        dict(live.get("properties") or {}),
        dict(folded.get("properties") or {}),
        held.action_properties,
    )
    provenance = _layer(
        dict(live.get("provenance") or {}),
        dict(folded.get("provenance") or {}),
        held.action_provenance,
    )
    actions = dict(live)
    for part, values in (("properties", properties), ("provenance", provenance)):
        if values or part in live:
            actions[part] = values
    return actions


def _refold_batch(session: Session, entity_ids: list[uuid.UUID]) -> int:
    entities = list(session.exec(select(Entity).where(col(Entity.id).in_(entity_ids))).all())
    profiles = {
        profile.entity_id: profile
        for profile in session.exec(
            select(EntityProfile).where(col(EntityProfile.entity_id).in_(entity_ids))
        ).all()
    }
    with_profile = [entity for entity in entities if entity.id in profiles]
    if not with_profile:
        return 0
    ledger = load_ledger_rows(session, with_profile)
    held = _held(session, [entity.id for entity in with_profile])
    rebuilt = 0
    for entity in with_profile:
        profile = profiles[entity.id]
        folded_overrides, folded_actions = ledger_layers(ledger[entity.id])
        entity_held = held.get(entity.id, Held())
        live_overrides = dict(profile.user_overrides or {})
        live_actions = dict(profile.action_writeback or {})
        overrides = merged_overrides(live_overrides, folded_overrides, entity_held)
        actions = merged_actions(live_actions, folded_actions, entity_held)
        if overrides == live_overrides and actions == live_actions:
            continue
        profile.user_overrides = overrides
        profile.action_writeback = actions
        session.add(profile)
        materialize_entity_profile(session, entity, existing_profile=profile)
        rebuilt += 1
    return rebuilt


def profile_entities_to_refold(
    session: Session, branch_id: uuid.UUID, changes: Iterable[Any]
) -> list[uuid.UUID]:
    """Main records whose profile the merge brings from the branch.

    Read before the branch joins Main: the Main records the branch built a
    profile for (its ``entity_profiles`` registry targets) and the Main records
    its committed working copies edit (their ``logical_resource_id``).
    """

    column = next(
        column
        for column in fact_columns()
        if column.table == "entity_profiles" and column.kind == "entity"
    )
    ids: set[uuid.UUID] = {
        target for batch in registry_target_batches(session, branch_id, column) for target in batch
    }
    ids.update(
        change.logical_resource_id
        for change in changes
        if change.resource_kind == "entity"
        and change.change_type != "deleted"
        and change.resource_id != change.logical_resource_id
    )
    return sorted(ids)


def refold_merged_profile_layers(
    session: Session, entity_ids: Iterable[uuid.UUID], done: StatementDone = ignore
) -> int:
    """Make each entity's Main profile layers equal its merged ledger; count rebuilt profiles.

    Runs in the flip after the branch joined Main, so Main scope reads the
    merged rows. Entities without a profile are skipped: a missing profile is
    built from the ledger when it is next read.
    """

    ordered = sorted(set(entity_ids))
    rebuilt = 0
    with project_branch_scope(None):
        for start in range(0, len(ordered), BATCH_SIZE):
            count = _refold_batch(session, ordered[start : start + BATCH_SIZE])
            rebuilt += count
            done("flip.profile_layers", count)
        session.flush()
    return rebuilt


__all__ = [
    "Held",
    "merged_actions",
    "merged_overrides",
    "profile_entities_to_refold",
    "refold_merged_profile_layers",
]
