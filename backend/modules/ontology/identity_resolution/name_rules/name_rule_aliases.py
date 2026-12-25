"""Propose alias families among duplicate name groups.

A name rule keyed on one name cannot say that `CIA` and `Central Intelligence
Agency` denote one entity, so those groups resolve to two entities however
confident each rule is. The adjudicator is not a safe fallback here: on real
archive data it called that exact pair `specialization_left_to_right` at 0.993 --
confidently wrong, because an acronym looks like a part of the thing it names.

So the report proposes families and a reader confirms them. These are CANDIDATES
only. Every heuristic below has a real false positive:

- an acronym can expand two ways in one corpus (`DDP` is both a directorate and,
  elsewhere, a person's initials),
- a spacing variant can be a different thing (`US Steel` vs `U S Steel` is fine,
  but `WH 4` vs `WH/4` may be a subunit),
- and containment is NOT alias: `JMWAVE` sits inside the CIA rather than naming
  it, so name-substring matching is deliberately absent.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.name_rules.name_rule_sql import (
    normalized_name_sql,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    candidate_type_scope,
    type_scope_predicate,
)

# Duplicate-name groups read per scan. Families are assembled through hash maps
# keyed on the acronym and the despaced name, so the cost is linear in the number
# of groups and this bound buys no performance -- it bounds the read and the
# payload only. It sits far above a real corpus (a 50k-entity type cannot have
# more duplicate-name groups than it has entities), and when it does bind the
# scan reports it rather than silently dropping the tail: alias recall past the
# bound is missing merges a reviewer would never learn about.
DEFAULT_CANDIDATE_GROUPS = 50_000
MIN_ACRONYM_LETTERS = 2


@dataclass(frozen=True)
class AliasCandidates:
    """Proposed families, plus what the scan actually looked at.

    The counts travel with the families so a reader can tell "no more families
    exist" from "the scan stopped before the tail of the corpus".
    """

    families: list[dict[str, Any]] = field(default_factory=list)
    #: Duplicate-name groups in scope, counted before the read bound applies.
    duplicate_groups: int = 0
    #: Groups the scan actually assembled families from.
    considered_groups: int = 0

    @property
    def truncated(self) -> bool:
        return self.considered_groups < self.duplicate_groups

    def scan_summary(self, *, families_listed: int | None = None) -> dict[str, Any]:
        """Report-shaped counts, matching how the name-group report states its own."""

        return {
            "duplicate_groups": self.duplicate_groups,
            "considered_groups": self.considered_groups,
            "groups_truncated": self.truncated,
            "families_found": len(self.families),
            "families_listed": (len(self.families) if families_listed is None else families_listed),
        }


def _acronym(normalized: str) -> str:
    """Initials of a multi-word name: 'central intelligence agency' -> 'cia'."""

    words = [word for word in normalized.split() if word]
    if len(words) < MIN_ACRONYM_LETTERS:
        return ""
    return "".join(word[0] for word in words)


def _despaced(normalized: str) -> str:
    return normalized.replace(" ", "")


def alias_candidates(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    limit_groups: int = DEFAULT_CANDIDATE_GROUPS,
) -> AliasCandidates:
    """Families of duplicate-name groups that plausibly name one entity.

    Returned strongest-first by the comparisons a family would remove, so a
    reviewer spends attention where it pays, alongside the counts that say
    whether the read bound cut the tail off.
    """

    # Same scope as the report these families are listed beside: the rigid
    # comparable family rather than the bare type name, and the branch overlay,
    # so a family proposed inside a branch is built from the names that branch
    # actually has. Without it a rule gets approved over names from Main and
    # from every other branch.
    scope = candidate_type_scope(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type=entity_type_name,
    )
    if scope.is_empty:
        return AliasCandidates()

    rows = session.execute(
        text(
            f"""
            WITH g AS (
                SELECT
                    {normalized_name_sql("e.canonical_name")} AS normalized_name,
                    min(e.canonical_name) AS display_name,
                    count(*)::bigint AS record_count
                FROM entities e
                WHERE e.project_id = :project_id
                  AND ((:tenant_id IS NULL AND e.tenant_id IS NULL)
                       OR e.tenant_id = :tenant_id)
                  AND {type_scope_predicate("e")}
                  AND e.archived_at IS NULL
                GROUP BY 1
                HAVING count(*) > 1
            )
            SELECT
                normalized_name,
                display_name,
                record_count,
                -- Counted over every group, before the bound below applies, so
                -- the caller can see when the tail was left unconsidered.
                count(*) OVER () AS duplicate_groups
            FROM g ORDER BY record_count DESC LIMIT :limit_groups
            """
        ),
        {
            "project_id": str(project_id),
            "tenant_id": str(tenant_id) if tenant_id else None,
            "limit_groups": limit_groups,
            **scope.sql_params(),
        },
    ).all()

    groups = {
        str(row.normalized_name): {
            "display_name": row.display_name,
            "record_count": int(row.record_count),
        }
        for row in rows
    }
    duplicate_groups = int(rows[0].duplicate_groups) if rows else 0

    # normalized name -> the family key it belongs to, so a name joins exactly
    # one family and the caller never gets overlapping proposals.
    family_of: dict[str, str] = {}
    families: dict[str, dict[str, Any]] = {}

    def link(primary: str, other: str, reason: str) -> None:
        if primary == other:
            return
        key = family_of.get(primary) or primary
        if family_of.get(other) == key:
            return
        if other in family_of:
            return
        family = families.setdefault(key, {"primary": key, "members": [], "reasons": []})
        family_of[primary] = key
        family_of[other] = key
        if other not in family["members"]:
            family["members"].append(other)
        if reason not in family["reasons"]:
            family["reasons"].append(reason)

    by_acronym: dict[str, str] = {}
    by_despaced: dict[str, list[str]] = {}
    for normalized in groups:
        acronym = _acronym(normalized)
        if acronym and acronym not in by_acronym:
            by_acronym[acronym] = normalized
        by_despaced.setdefault(_despaced(normalized), []).append(normalized)

    for normalized in groups:
        # An acronym group whose letters expand to another group's name.
        expansion = by_acronym.get(normalized)
        if expansion and expansion in groups:
            # The acronym is the shorter surface; keep the expansion as primary
            # so the stored display name is the readable one.
            link(expansion, normalized, "acronym_expansion")

    for _despaced_key, names in by_despaced.items():
        if len(names) < 2:
            continue
        primary = max(names, key=lambda name: groups[name]["record_count"])
        for other in names:
            link(primary, other, "spacing_or_punctuation_variant")

    proposals: list[dict[str, Any]] = []
    for key, family in families.items():
        members = [key, *family["members"]]
        records = sum(groups[name]["record_count"] for name in members)
        # What a family removes beyond ruling each name on its own: the cross
        # pairs the adjudicator would otherwise have to judge.
        within = sum(
            groups[name]["record_count"] * (groups[name]["record_count"] - 1) // 2
            for name in members
        )
        proposals.append(
            {
                "primary": groups[key]["display_name"],
                "primary_normalized": key,
                "members": [
                    {
                        "normalized_name": name,
                        "display_name": groups[name]["display_name"],
                        "record_count": groups[name]["record_count"],
                    }
                    for name in members
                ],
                "record_count": records,
                "cross_pairs": records * (records - 1) // 2 - within,
                "reasons": family["reasons"],
            }
        )
    proposals.sort(key=lambda proposal: proposal["cross_pairs"], reverse=True)
    return AliasCandidates(
        families=proposals,
        duplicate_groups=duplicate_groups,
        considered_groups=len(groups),
    )
