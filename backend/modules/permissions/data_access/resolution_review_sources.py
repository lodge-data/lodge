"""Exact, durable membership and source evidence for a resolution application."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.identity_resolution.revisions.revision_read_model import (
    stage_read_model_membership_tables,
)
from backend.modules.permissions.data_access.rule_store import RuleConflict

PAGE = 500
_PAIR_TABLES = {
    "new": "tmp_entity_graph_new_merged_members",
    "previous": "tmp_entity_graph_previous_merged_members",
}
_MEMBER_IDS = """
    SELECT member_id AS id FROM lodge_private.resolution_review_pairs WHERE review_id=:review
    UNION SELECT canonical_id FROM lodge_private.resolution_review_pairs WHERE review_id=:review
"""


def _pairs(session: Session, revision: EntityGraphRevision):
    previous = active_entity_graph_revision_id(session, project_id=revision.project_id)
    staging = stage_read_model_membership_tables(
        session, revision=revision, previous_revision_id=previous
    )
    tables = dict(_PAIR_TABLES)
    if not staging.previous_has_memberships:
        tables.pop("previous")
    return previous, tables


def capture_pairs(session: Session, review: uuid.UUID, revision: EntityGraphRevision) -> None:
    previous, tables = _pairs(session, revision)
    session.execute(
        text("DELETE FROM lodge_private.resolution_review_pairs WHERE review_id=:review"),
        {"review": review},
    )
    for plane, table in tables.items():
        session.execute(
            text(
                "INSERT INTO lodge_private.resolution_review_pairs "
                "(review_id,plane,member_id,canonical_id) "
                f"SELECT :review,:plane,member_entity_id,canonical_entity_id FROM {table}"
            ),
            {"review": review, "plane": plane},
        )
    session.execute(
        text(
            "UPDATE lodge_private.resolution_input_reviews SET "
            "previous_revision_id=:previous WHERE id=:review"
        ),
        {"review": review, "previous": previous},
    )


def assert_pairs(session: Session, review: dict[str, Any], revision: EntityGraphRevision) -> None:
    previous, tables = _pairs(session, revision)
    if previous != review["previous_revision_id"]:
        raise RuleConflict("The active resolution changed. Review the new source.")
    for plane, table in _PAIR_TABLES.items():
        query = (
            f"SELECT member_entity_id,canonical_entity_id FROM {table}"
            if plane in tables
            else "SELECT NULL::uuid,NULL::uuid WHERE false"
        )
        changed = session.scalar(
            text(
                "WITH expected AS (SELECT member_id,canonical_id FROM "
                "lodge_private.resolution_review_pairs WHERE review_id=:review AND plane=:plane),"
                f"actual AS ({query}) "
                "SELECT EXISTS((SELECT * FROM expected EXCEPT SELECT * FROM actual) "
                "UNION ALL (SELECT * FROM actual EXCEPT SELECT * FROM expected))"
            ),
            {"review": review["id"], "plane": plane},
        )
        if changed:
            raise RuleConflict("The resolution membership changed. Review the new source.")


def _page(session: Session, review: uuid.UUID, kind: str, after: uuid.UUID | None, *, lock: bool):
    table = "entities" if kind == "entity" else "entity_relationships"
    predicate = (
        f"r.id IN ({_MEMBER_IDS})"
        if kind == "entity"
        else f"(r.from_entity_id IN ({_MEMBER_IDS}) OR r.to_entity_id IN ({_MEMBER_IDS}))"
    )
    # Every value the fold can copy is retained. Operational timestamps and
    # classification cache identifiers do not alter those source values.
    return session.execute(
        text(
            "SELECT r.id,lodge_private.grant_input_semantic(:kind,to_jsonb(r)) "
            "- ARRAY['updated_at','access_tuple_id']::text[] AS facts "
            f"FROM {table} r JOIN lodge_private.resolution_input_reviews v ON v.id=:review "
            "WHERE r.project_id=v.project_id AND r.tenant_id IS NOT DISTINCT FROM v.tenant_id "
            f"AND {predicate} AND (CAST(:after AS uuid) IS NULL OR r.id>:after) "
            "ORDER BY r.id LIMIT :limit" + (" FOR UPDATE OF r" if lock else "")
        ),
        {"review": review, "after": after, "kind": kind, "limit": PAGE},
    ).all()


def sources(
    session: Session,
    review: uuid.UUID,
    *,
    capture: bool,
    step: Callable[[int], None],
) -> int:
    import json

    processed = 0
    if capture:
        session.execute(
            text("DELETE FROM lodge_private.resolution_review_inputs WHERE review_id=:review"),
            {"review": review},
        )
    for kind in ("entity", "relationship"):
        after = None
        seen = 0
        while page := _page(session, review, kind, after, lock=not capture):
            if capture:
                session.execute(
                    text(
                        "INSERT INTO "
                        "lodge_private.resolution_review_inputs(review_id,target_kind,target_id,facts)"
                        " "
                        "SELECT :review,:kind,(r->>'id')::uuid,r->'facts' "
                        "FROM jsonb_array_elements(CAST(:rows AS jsonb)) r"
                    ),
                    {
                        "review": review,
                        "kind": kind,
                        "rows": json.dumps(
                            [{"id": identifier, "facts": facts} for identifier, facts in page],
                            default=str,
                        ),
                    },
                )
            else:
                expected = {
                    identifier: facts
                    for identifier, facts in session.execute(
                        text(
                            "SELECT target_id,facts FROM "
                            "lodge_private.resolution_review_inputs WHERE review_id=:review "
                            "AND target_kind=:kind AND target_id=ANY(:ids)"
                        ),
                        {"review": review, "kind": kind, "ids": [row[0] for row in page]},
                    ).all()
                }
                if any(expected.get(identifier) != facts for identifier, facts in page):
                    raise RuleConflict("A resolution input changed. Review the current source.")
            seen += len(page)
            processed += len(page)
            after = page[-1][0]
            step(processed)
        if not capture and seen != session.scalar(
            text(
                "SELECT count(*) FROM lodge_private.resolution_review_inputs WHERE "
                "review_id=:review AND target_kind=:kind"
            ),
            {"review": review, "kind": kind},
        ):
            raise RuleConflict("A resolution input was removed. Review the current source.")
    return processed


def evidence_digest(session: Session, review: uuid.UUID) -> str:
    # Stream an unambiguous ordered digest; evidence itself remains complete in
    # the private store, and no project-sized JSON array is constructed.
    import hashlib

    digest = hashlib.sha256()
    for query in (
        "SELECT jsonb_build_array(revision_snapshot,rule_versions,previous_revision_id)::text "
        "FROM lodge_private.resolution_input_reviews WHERE id=:review",
        "SELECT jsonb_build_array(plane,member_id,canonical_id)::text FROM "
        "lodge_private.resolution_review_pairs WHERE review_id=:review ORDER BY "
        "plane,member_id",
        "SELECT jsonb_build_array(target_kind,target_id,facts)::text FROM "
        "lodge_private.resolution_review_inputs WHERE review_id=:review ORDER BY "
        "target_kind,target_id",
        "SELECT jsonb_build_array(target_kind,target_id,before_row,after_row)::text FROM "
        "lodge_private.resolution_review_changes WHERE review_id=:review ORDER BY "
        "target_kind,target_id",
    ):
        for value in session.execute(text(query), {"review": review}).scalars().yield_per(PAGE):
            payload = value.encode()
            digest.update(len(payload).to_bytes(8, "big"))
            digest.update(payload)
    return digest.hexdigest()
