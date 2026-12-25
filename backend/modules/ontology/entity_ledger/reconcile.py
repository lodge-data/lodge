"""Fold an entity's mentions into its properties and context when one arrives."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlmodel import Session

from backend.core.ontology.registry.mention_fold import (
    CONTEXT_SEPARATOR,
    Mention,
    fold_context,
    fold_properties,
    foreign_segments,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.modules.ontology.entity_ledger.fold import fold_action_writeback, fold_user_overrides
from backend.modules.ontology.entity_ledger.mentions import (
    PROJECTED,
    contribution_mention,
    latest_prior_order,
    load_mentions,
)
from backend.modules.ontology.entity_ledger.store import load_ledger_rows


def reconcile_mentions(
    session: Session,
    entity: Entity,
    contribution: OntologyEntityContribution,
    previous: Mapping[str, Any] | None,
    names: set[str],
    *,
    new_document: bool = True,
) -> None:
    """Set the properties ``contribution`` names, and the context, from all mentions.

    ``previous`` is the entity's governed property read. A stored value no
    mention explains (written by another source) stays ahead of the mentions.
    Names a person or an operation owns keep their overlay value, and a
    person's summary owns the context.

    A contribution that sorts after every other mention cannot change a winner,
    so it is applied to the stored values on their own (one indexed read, however
    many mentions the entity has). One that sorts earlier than some mention, or a
    contribution projected again, folds all the entity's mentions.
    """

    ledger = load_ledger_rows(session, [entity])[entity.id]
    overrides = fold_user_overrides(ledger)
    owned = set(overrides.get("properties") or {}) | set(
        fold_action_writeback(ledger).get("properties") or {}
    )
    arriving = contribution_mention(contribution)
    again = contribution.status == PROJECTED and contribution.canonical_entity_id == entity.id
    newest = None if again else latest_prior_order(session, entity, ledger, exclude=contribution.id)
    in_order = not again and (newest is None or arriving.order > newest)
    if in_order:
        _apply_latest(
            entity, arriving, previous, names - owned, new_document, "summary" in overrides
        )
        return
    prior = load_mentions(session, entity, ledger, exclude=contribution.id)
    mentions = [*prior, arriving]
    if previous is not None and names:
        explained = fold_properties(prior)
        base = {
            name: previous[name]
            for name in names
            if previous.get(name) and previous[name] != explained.get(name)
        }
        folded = fold_properties(mentions, base)
        merged = dict(previous)
        merged.update({name: folded[name] for name in names - owned if name in folded})
        entity.properties = merged
    if "summary" not in overrides:
        foreign = foreign_segments(entity.context_summary, fold_context(prior))
        entity.context_summary = fold_context(mentions, foreign)


def _apply_latest(
    entity: Entity,
    arriving: Mention,
    previous: Mapping[str, Any] | None,
    names: set[str],
    new_document: bool,
    summary_owned: bool,
) -> None:
    if previous is not None and names:
        stored = {name: previous[name] for name in names if name in previous}
        only = Mention(
            arriving.order,
            {name: arriving.properties[name] for name in names if name in arriving.properties},
            "",
            None,
        )
        folded = fold_properties([only], stored)
        merged = dict(previous)
        merged.update({name: folded[name] for name in names if name in folded})
        entity.properties = merged
    if not summary_owned and arriving.context and (arriving.document is None or new_document):
        entity.context_summary = (
            f"{entity.context_summary}{CONTEXT_SEPARATOR}{arriving.context}"
            if entity.context_summary
            else arriving.context
        )
