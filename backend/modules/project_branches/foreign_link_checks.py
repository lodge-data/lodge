"""A branch of project B may link into project A's Main; the merge re-resolves those links.

The owner can change between the day the branch made a link and the day it
merges. Each foreign endpoint of the branch's own relationships is resolved
again, on the owner's Main, through the owner's membership and tombstones:

* live: nothing to do;
* merged into another entity: reads follow the owner's redirect, while the
  link and its source evidence retain their original endpoint;
* tombstoned, archived without a successor, or gone: the merge is refused
  until a person resolves it (removes the link or restores the target). The
  refusal names every such link. Nothing is dropped silently.

Entities that this branch deletes in its own project may have inbound links
from other projects; the readiness report lists them by project.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.foreign_inbound import (
    InboundLinks,
    inbound_links_for_entities,
)
from backend.modules.ontology.relationship_foreign_integrity import (
    RELATIONSHIP_ENDPOINTS_SQL,
    owner_main_revisions,
)
from backend.modules.project_branches.branch_checks_global import check

CHECK_NAME = "foreign_link_targets"
INBOUND_CHECK_NAME = "foreign_inbound_links"

_BRANCH_LINKS_SQL = f"""
        SELECT r.id AS relationship_id, r.relationship_type,
               endpoint.entity_id, endpoint.owner_project_id
        FROM entity_relationships r{RELATIONSHIP_ENDPOINTS_SQL}
        WHERE r.project_branch_id = :branch_id
          AND endpoint.owner_project_id IS NOT NULL
"""
# Each foreign endpoint's owner and the owner's Main revision, both passed in.
# An endpoint resolves to the owner's survivor, else itself. The resolved key is
# materialized first, so the entity and tombstone joins compare a plain column
# and keep their primary keys as index conditions under row security (see
# ``backend.core.db.row_security_joins``).
_PROBLEMS_SQL = f"""
    WITH linked AS (
        SELECT * FROM unnest(
            CAST(:relationship_ids AS uuid[]), CAST(:relationship_types AS text[]),
            CAST(:entity_ids AS uuid[]), CAST(:owner_project_ids AS uuid[]),
            CAST(:revision_ids AS uuid[])
        ) AS given(relationship_id, relationship_type, entity_id, owner_project_id, revision_id)
    ), resolved AS MATERIALIZED (
        SELECT linked.*,
               COALESCE(redirect.canonical_entity_id, linked.entity_id) AS target_entity_id
        FROM linked
        LEFT JOIN entity_graph_effective_memberships redirect
          ON redirect.revision_id = linked.revision_id
         AND redirect.member_entity_id = linked.entity_id
         AND redirect.canonical_entity_id <> redirect.member_entity_id
         AND EXISTS (
             SELECT 1 FROM entity_graph_effective_membership_completions completion
             WHERE completion.revision_id = redirect.revision_id
         )
    )
    SELECT linked.relationship_id, linked.relationship_type, linked.entity_id,
           linked.owner_project_id, owner_project.name AS owner_project_name,
           CASE WHEN gone_marker.entity_id IS NOT NULL THEN 'tombstoned'
                WHEN owner_entity.id IS NULL THEN 'missing'
                ELSE 'archived' END AS state,
           gone_marker.reason
    FROM resolved linked
    JOIN projects owner_project ON owner_project.id = linked.owner_project_id
    LEFT JOIN entities owner_entity
      ON owner_entity.id = linked.target_entity_id
     AND owner_entity.project_id = linked.owner_project_id
     AND {main_owned_sql("owner_entity", table="entities")}
    LEFT JOIN entity_tombstones gone_marker
      ON gone_marker.entity_id = linked.target_entity_id
     AND gone_marker.owning_branch_id IS NULL
     AND (owner_entity.id IS NULL OR owner_entity.archived_at IS NOT NULL)
    WHERE owner_entity.id IS NULL
       OR owner_entity.archived_at IS NOT NULL
    ORDER BY owner_project.name, linked.relationship_id, linked.entity_id
"""


def _branch_links(session: Session, branch_id: uuid.UUID) -> list[Any]:
    return list(session.execute(text(_BRANCH_LINKS_SQL), {"branch_id": branch_id}).all())


def _problems(
    session: Session, links: list[Any], revisions: dict[uuid.UUID, uuid.UUID]
) -> list[Any]:
    """Foreign endpoints of ``links`` that ended on the owner's Main.

    A tombstone counts only while its row is gone or archived: an entity the
    owner archived and later revived is live again, whatever tombstone it kept.
    """

    return list(
        session.execute(
            text(_PROBLEMS_SQL),
            {
                "relationship_ids": [row.relationship_id for row in links],
                "relationship_types": [row.relationship_type for row in links],
                "entity_ids": [row.entity_id for row in links],
                "owner_project_ids": [row.owner_project_id for row in links],
                "revision_ids": [revisions.get(row.owner_project_id) for row in links],
            },
        ).mappings()
    )


def deleted_entity_ids(session: Session, branch_id: uuid.UUID) -> list[uuid.UUID]:
    """The Main entities this branch deletes, by their logical ids."""

    return list(
        session.execute(
            text(
                "SELECT DISTINCT logical_resource_id FROM project_branch_changes "
                "WHERE branch_id = :branch_id AND resource_kind = 'entity' "
                "AND change_type = 'deleted'"
            ),
            {"branch_id": branch_id},
        ).scalars()
    )


def unresolved_foreign_targets(session: Session, branch_id: uuid.UUID) -> list[dict[str, Any]]:
    """Every foreign endpoint of the branch's links that can no longer be linked to."""

    links = _branch_links(session, branch_id)
    if not links:
        return []
    revisions = owner_main_revisions(session, (row.owner_project_id for row in links))
    return [_problem(row) for row in _problems(session, links, revisions)]


def _problem(row: Any) -> dict[str, Any]:
    return {
        "relationship_id": str(row["relationship_id"]),
        "relationship_type": row["relationship_type"],
        "entity_id": str(row["entity_id"]),
        "project_id": str(row["owner_project_id"]),
        "project_name": row["owner_project_name"],
        "state": row["state"],
        "reason": row["reason"],
    }


def _describe(problem: dict[str, Any]) -> str:
    state = {
        "tombstoned": f"deleted ({problem['reason']})",
        "missing": "no longer exists",
        "archived": "archived",
    }[problem["state"]]
    return (
        f"{problem['relationship_type']} link {problem['relationship_id']} to "
        f"{problem['entity_id']} in {problem['project_name']} ({state})"
    )


def foreign_link_targets_check(
    session: Session, branch: ProjectBranch, *, include_details: bool = True
) -> dict[str, Any]:
    """Readiness entry: links into other projects whose target ended there."""

    problems = unresolved_foreign_targets(session, branch.id)
    if not problems:
        return check(CHECK_NAME, True, "Every link into another project still has its target")
    lead = (
        f"{len(problems):,} link(s) point at records another project has since deleted or archived"
    )
    if not include_details:
        message = f"{lead}. Review the branch's foreign-link check before merging."
        return {**check(CHECK_NAME, False, message, count=len(problems)), "explain": True}
    named = "; ".join(_describe(problem) for problem in problems[:5])
    more = "; ..." if len(problems) > 5 else ""
    message = f"{lead}: {named}{more}. Remove each link or restore its target, then merge again."
    return {
        **check(CHECK_NAME, False, message, count=len(problems)),
        "targets": problems,
        "explain": True,
    }


def inbound_link_check(
    session: Session,
    branch: ProjectBranch,
    deleted_ids: list[uuid.UUID],
    *,
    include_details: bool = False,
) -> dict[str, Any]:
    """Informational entry: deleted entities that other projects link to, by project.

    The verdict a system worker persists carries counts only, because people
    with different project permissions read it later. A person's own review
    asks with ``include_details`` and gets the links grouped by linking project,
    named only when that person can read it ("Restricted projects" otherwise).
    """

    found = inbound_links_for_entities(session, deleted_ids)
    if not found:
        return {
            **check(INBOUND_CHECK_NAME, True, "No deleted entity has links from other projects"),
            "informational": True,
        }
    count = sum(item.links for links in found.values() for item in links)
    summary = (
        f"{len(found):,} deleted entity(ies) have {count:,} links from other projects. "
        "They are archived and tombstoned, not removed, so those links show a deleted record."
    )
    if not include_details:
        return {
            **check(INBOUND_CHECK_NAME, True, summary, count=len(found)),
            "informational": True,
        }
    projects = _links_by_project(found)
    named = ", ".join(
        f"{item['project_name']} ({item['links']:,} link{'' if item['links'] == 1 else 's'})"
        for item in projects
    )
    return {
        **check(
            INBOUND_CHECK_NAME, True, f"{summary} Linking projects: {named}.", count=len(found)
        ),
        "projects": projects,
        "informational": True,
    }


def _links_by_project(found: dict[uuid.UUID, list[InboundLinks]]) -> list[dict[str, Any]]:
    totals: dict[uuid.UUID | None, dict[str, Any]] = {}
    for entity_links in found.values():
        for item in entity_links:
            entry = totals.setdefault(
                item.project_id,
                {
                    "project_id": str(item.project_id) if item.project_id else None,
                    "project_name": item.project_name,
                    "links": 0,
                    "entities": 0,
                },
            )
            entry["links"] += item.links
            entry["entities"] += 1
    return sorted(
        totals.values(), key=lambda item: (item["project_name"].lower(), item["project_id"] or "")
    )


def lock_and_check_foreign_targets(session: Session, branch_id: uuid.UUID) -> None:
    """Recheck targets under locks in the final merge transaction.

    Retain the link's original endpoint as evidence. Normal reads resolve it
    through the owner's current membership without rewriting its contributions.
    The branch's edges are read once. The owner projects, then the endpoints and
    the entities they redirect to, are locked in id order, and the check runs on
    the rows already read.
    """
    links = _branch_links(session, branch_id)
    if not links:
        return
    owner_projects = sorted({row.owner_project_id for row in links}, key=str)
    session.execute(
        text(
            "SELECT p.id FROM projects p WHERE p.id = ANY(CAST(:ids AS uuid[])) "
            "ORDER BY p.id FOR SHARE"
        ),
        {"ids": owner_projects},
    )
    revisions = owner_main_revisions(session, (row.owner_project_id for row in links))
    endpoints = sorted({(row.entity_id, row.owner_project_id) for row in links}, key=str)
    session.execute(
        text(
            "SELECT e.id FROM entities e WHERE e.id = ANY(ARRAY("
            "SELECT endpoint.entity_id FROM unnest(CAST(:entity_ids AS uuid[])) "
            "AS endpoint(entity_id) "
            "UNION SELECT m.canonical_entity_id "
            "FROM unnest(CAST(:entity_ids AS uuid[]), CAST(:revision_ids AS uuid[])) "
            "AS endpoint(entity_id, revision_id) "
            "JOIN entity_graph_effective_memberships m "
            "ON m.revision_id = endpoint.revision_id "
            "AND m.member_entity_id = endpoint.entity_id"
            ")) ORDER BY e.id FOR SHARE"
        ),
        {
            "entity_ids": [entity_id for entity_id, _ in endpoints],
            "revision_ids": [revisions.get(project_id) for _, project_id in endpoints],
        },
    )
    problems = _problems(session, links, revisions)
    if problems:
        raise ValueError(
            f"Cannot merge {len(problems):,} links whose targets were deleted or archived. "
            "Review the branch's foreign-link check."
        )


__all__ = [
    "CHECK_NAME",
    "deleted_entity_ids",
    "INBOUND_CHECK_NAME",
    "foreign_link_targets_check",
    "inbound_link_check",
    "lock_and_check_foreign_targets",
    "unresolved_foreign_targets",
]
