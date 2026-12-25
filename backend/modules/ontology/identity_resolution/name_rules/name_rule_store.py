"""Read and apply approved name rules, which live on the resolution contract.

Rules are policy about how a type resolves, so they sit beside
``cannot_link_rules`` on ``EntityResolutionContract`` rather than in a table of
their own. That inherits versioning, branch scope, purge, and the contract edit
path -- and it means a run, which pins ``contract_id`` and ``contract_version``,
stays reproducible: the rules that produced its deterministic merges are
recoverable from the version it recorded, which an unversioned side table could
not promise.

Applying rules therefore mints a NEW contract version, exactly as editing any
other contract policy does. Changes apply as a BATCH for that reason: a reviewer
settling twelve names should produce one version, not twelve.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_NAME_RULE_DECISIONS,
    RESOLUTION_NAME_RULE_SAME_ENTITY,
    EntityResolutionContract,
)
from backend.modules.ontology.identity_resolution.name_rules.name_rule_sql import (
    normalize_name,
)

APPROVED_VIA = ("human", "agent")

#: Aliases one rule may carry. Every alias is another normalised name the rule
#: merges into the same entity, so an unbounded list is an unbounded merge
#: instruction persisted in a single contract row, copied forward into every
#: later version. The agent's per-call rule cap bounds how many RULES arrive,
#: not how wide any one of them is.
MAX_ALIASES_PER_RULE = 50


class InvalidNameRuleError(ValueError):
    """A rule that would never match, or whose decision is not a decision."""


def active_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> EntityResolutionContract | None:
    """The enabled contract in force for the caller's checked-out scope.

    The branch overlay is ambient (it is applied to the SELECT by the branch
    scope hook), so inside a branch this sees Main's contracts plus the
    branch's own. ``version DESC`` is what picks between them: versions are
    numbered across scopes, so a branch's successor always outranks the Main
    row it was derived from and a branch reads its own name rules.
    """

    statement = (
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.entity_type_name) == entity_type_name)
        .where(col(EntityResolutionContract.enabled).is_(True))
    )
    # Mirrors the contracts listing route: a NULL-tenant project matches only
    # NULL-tenant rows, never every tenant's.
    if tenant_id is None:
        statement = statement.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        statement = statement.where(col(EntityResolutionContract.tenant_id) == tenant_id)
    return session.exec(statement.order_by(col(EntityResolutionContract.version).desc())).first()


def rule_names(entry: dict[str, Any]) -> list[str]:
    """Every normalised name a rule covers: its own, plus any aliases."""

    names = [str(entry.get("normalized_name") or "")]
    names += [str(alias) for alias in (entry.get("aliases") or [])]
    return [name for name in names if name]


def name_rules_for(contract: EntityResolutionContract | None) -> dict[str, dict[str, Any]]:
    """A contract's rules, keyed by EVERY normalised name each one covers.

    An alias rule appears under each of its names, so a lookup by the name a
    reader is holding finds the rule regardless of which spelling they used.
    """

    rules: dict[str, dict[str, Any]] = {}
    for entry in (contract.name_rules if contract else None) or []:
        if not isinstance(entry, dict):
            continue
        for name in rule_names(entry):
            rules[name] = entry
    return rules


def stored_name_rules(contract: EntityResolutionContract | None) -> list[dict[str, Any]]:
    """The rules as stored -- one entry per rule, not one per covered name."""

    return [
        entry
        for entry in (contract.name_rules if contract else None) or []
        if isinstance(entry, dict) and entry.get("normalized_name")
    ]


def _rule_entry(
    *,
    name: str,
    decision: str,
    note: str | None,
    approved_by: uuid.UUID | None,
    approved_via: str,
    aliases: list[str] | None = None,
) -> dict[str, Any]:
    if decision not in RESOLUTION_NAME_RULE_DECISIONS:
        raise InvalidNameRuleError(
            f"unknown name-rule decision {decision!r}; "
            f"expected one of {', '.join(RESOLUTION_NAME_RULE_DECISIONS)}"
        )
    if approved_via not in APPROVED_VIA:
        raise InvalidNameRuleError(f"unknown approved_via {approved_via!r}")
    normalized = normalize_name(name)
    if not normalized:
        # A rule on an empty normalised name would match every record whose
        # name is punctuation-only and merge an arbitrary set of them.
        raise InvalidNameRuleError(f"name {name!r} normalises to an empty string")
    requested_aliases = list(aliases or [])
    if len(requested_aliases) > MAX_ALIASES_PER_RULE:
        raise InvalidNameRuleError(
            f"rule for {name!r} carries {len(requested_aliases)} aliases, which "
            f"exceeds the {MAX_ALIASES_PER_RULE} per-rule limit; split it into "
            "several rules or narrow the alias set"
        )
    normalized_aliases: list[str] = []
    for alias in requested_aliases:
        normalized_alias = normalize_name(str(alias))
        if not normalized_alias:
            raise InvalidNameRuleError(f"alias {alias!r} normalises to an empty string")
        if normalized_alias != normalized and normalized_alias not in normalized_aliases:
            normalized_aliases.append(normalized_alias)
    if normalized_aliases and decision != RESOLUTION_NAME_RULE_SAME_ENTITY:
        # Aliases assert that several names denote ONE thing. Attaching them to
        # a rejection would be saying "these are the same, and also send them
        # to the adjudicator", which is not a decision.
        raise InvalidNameRuleError(
            f"aliases are only meaningful on a {RESOLUTION_NAME_RULE_SAME_ENTITY} rule"
        )
    return {
        "normalized_name": normalized,
        "display_name": name,
        "decision": decision,
        "note": note,
        "approved_by": str(approved_by) if approved_by else None,
        "approved_via": approved_via,
        "aliases": normalized_aliases,
    }


def apply_name_rules(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    changes: list[dict[str, Any]],
    approved_by: uuid.UUID | None = None,
    approved_via: str = "human",
) -> tuple[EntityResolutionContract, list[dict[str, Any]]]:
    """Apply a batch of decisions, returning the contract now in force.

    A change whose ``decision`` is ``None`` removes that name's rule. A change
    carrying ``aliases`` declares that several names denote one entity, and
    ABSORBS any standalone rule on those names -- otherwise a name would belong
    to two rules and the lane would build two overlapping stars over the same
    records. Every change is validated before anything is written, so one
    malformed entry cannot leave a half-applied version behind.
    """

    contract = active_contract(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
    )
    if contract is None:
        raise InvalidNameRuleError(
            f"no enabled resolution contract for {entity_type_name!r}; "
            "name rules are contract policy and need a contract to live on"
        )

    before = {entry["normalized_name"]: entry for entry in stored_name_rules(contract)}
    rules = dict(before)
    for change in changes:
        name = str((change or {}).get("name") or "")
        decision = (change or {}).get("decision")
        if decision is None:
            rules.pop(normalize_name(name), None)
            continue
        entry = _rule_entry(
            name=name,
            decision=str(decision),
            note=(change or {}).get("note"),
            approved_by=approved_by,
            approved_via=approved_via,
            aliases=(change or {}).get("aliases"),
        )
        covered = set(rule_names(entry))
        for existing_key in [
            key
            for key, existing in rules.items()
            if key != entry["normalized_name"] and covered.intersection(rule_names(existing))
        ]:
            rules.pop(existing_key, None)
        rules[entry["normalized_name"]] = entry

    applied = [rules[key] for key in sorted(rules)]
    if applied == [before[key] for key in sorted(before)]:
        # Minting a version for a no-op would make contract history unreadable.
        return contract, applied

    # The shared supersede path: it carries every policy value forward by
    # reflection, so approving a name rule cannot reset ``review_mode``, the
    # activation gate, or any field added to the contract later. It is also
    # scope-local. Inside a project branch the active contract is usually
    # Main's row, and assigning ``enabled`` on it is refused by the branch
    # write guard -- the defect that made this tool unusable in the normal
    # agent workflow, which always branches before mutating. So it disables
    # only the lineage this scope owns and lets the successor (numbered across
    # scopes, so it always outranks Main's) win the ``version DESC`` read
    # ``active_contract`` performs under the branch overlay. Main's contract is
    # left alone until the branch merges.
    #
    # Imported here rather than at module scope: ``contract_admin`` pulls in
    # the identity-resolution package surface, and this module is imported from
    # inside it.
    from backend.modules.ontology.identity_resolution.contract_admin import (
        supersede_contract,
    )

    overrides: dict[str, Any] = {"name_rules": applied}
    if approved_by is not None:
        overrides["updated_by"] = approved_by
    successor = supersede_contract(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        current=contract,
        **overrides,
    )
    return successor, applied
