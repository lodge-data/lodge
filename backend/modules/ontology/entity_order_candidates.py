"""Top-of-order candidates: a short ordered page without sorting every entity.

A property ``order_by`` sorts through a per-entity lateral lookup, so the
first six news items by ``published_at`` used to visit all 28,000 news items
and read each one's value from a 25 GB table before the sort could keep six.

The typed sidecar indexes are already ordered by value. The first K raw values
read there name a candidate set, and the unchanged page query restricted to
that set returns the same page whenever the page provably ends strictly
inside the candidates' range. Every visibility, marking, policy and branch
guard still runs in that query; the candidates only narrow which entities it
considers. When the proof fails the caller runs the unrestricted query.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from itertools import product
from typing import Any, Mapping, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import MAIN_MEMBER_BRANCHES_SQL, branch_owned_sql
from backend.core.ontology.branch_visibility_arms import main_arms_sql
from backend.modules.ontology.entity_ordering import EntityOrder, direction_sql
from backend.modules.ontology.property_filters import TYPED_SIDECAR_COLUMNS

# Each property order the sidecar indexes serve, as ordered scans over
# (project_id, tenant_id, property_name, <index column>). Every branch yields
# exactly ``sort_value_sql`` for its rows: a date sorts on its instant, or on
# its bare day where it has no instant, so it is two scans.
_NUMBER = TYPED_SIDECAR_COLUMNS["number"]
_BRANCHES: dict[str, tuple[tuple[str, str, str], ...]] = {
    "number": ((_NUMBER, _NUMBER, ""),),
    "date": (
        ("value_timestamp", "value_timestamp", ""),
        ("value_date", "value_date::timestamptz", "AND value_timestamp IS NULL"),
    ),
}
MAX_CANDIDATE_ROWS = 1_000
#: A name order reads its candidates straight from the ordered name indexes,
#: which is far cheaper per row than a property order's sidecar lookups, so it
#: serves a larger window: the chunks of a directory walk (``related_entity_scan``).
MAX_NAME_CANDIDATE_ROWS = 8_192
_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class OrderCandidates:
    key: str
    entity_ids: list[uuid.UUID]
    # The last candidate's value: no entity outside the set can sort before
    # it. None when the scan read every value the key has.
    cutoff: Any | None
    descending: bool
    # The scan read every row of an order whose sort value is never NULL, so the
    # candidates are all there is and a short page is the whole answer.
    exhaustive: bool = False

    def proves(self, sort_values: Sequence[Any], limit: int) -> bool:
        """Whether a restricted page is the page the full query would return."""

        if self.exhaustive:
            proven = True
        elif len(sort_values) < limit or sort_values[-1] is None:
            proven = False
        elif self.cutoff is None:
            proven = True
        else:
            last = sort_values[-1]
            proven = bool(last > self.cutoff if self.descending else last < self.cutoff)
        if not proven:
            # Each miss costs this read plus the full sort; a steady stream of
            # these for one key means the fast path is not paying for itself.
            _log.info(
                "ordered page candidates did not prove the page; full sort for %r "
                "(%d of %d rows, %d candidates)",
                self.key,
                len(sort_values),
                limit,
                len(self.entity_ids),
            )
        return proven


def order_candidates(
    session: Session,
    order: EntityOrder,
    *,
    params: Mapping[str, Any],
    rows_needed: int,
    after: Any | None = None,
) -> OrderCandidates | None:
    """The entities holding the first raw values of the sort key, or None.

    ``after`` is a cursor's boundary value: the scan starts there, inclusive,
    because rows tied with the boundary may still follow it by id. None means
    this order has no ordered index to read, or the page is too deep for a
    candidate window to be cheaper than the full sort.
    """

    if order.kind == "builtin" and order.key == "name":
        return _name_candidates(session, order, params=params, rows_needed=rows_needed, after=after)
    branches = _BRANCHES.get(order.value_type)
    if order.kind != "property" or branches is None or rows_needed > MAX_CANDIDATE_ROWS:
        return None
    window = rows_needed * 4 + 64
    direction = direction_sql(order)
    bound = ("<=" if order.direction == "desc" else ">=") if after is not None else None
    # The page's sort join accepts rows whose project and tenant are NULL, so
    # each scope combination is its own equality prefix of the index.
    projects = ("project_id IS NULL", "project_id = :project_id")
    tenants = ("tenant_id IS NULL",) + (("tenant_id = :tenant_id",) if params["tenant_id"] else ())
    scans = [
        f"""(SELECT entity_id, {value} AS sort_value
        FROM ontology_property_values
        WHERE {project} AND {tenant} AND property_name = :order_key
          AND {column} IS NOT NULL AND entity_id IS NOT NULL {extra}
          {f"AND {value} {bound} :candidate_after" if bound else ""}
        ORDER BY {column} {direction}
        LIMIT :candidate_window)"""
        for (column, value, extra), project, tenant in product(branches, projects, tenants)
    ]
    rows = session.execute(
        text(
            f"""
            SELECT entity_id, sort_value
            FROM ({" UNION ALL ".join(scans)}) candidate
            ORDER BY sort_value {direction}
            LIMIT :candidate_window
            """
        ),
        {
            "project_id": params["project_id"],
            "tenant_id": params["tenant_id"],
            "order_key": order.key,
            "candidate_window": window,
            "candidate_after": after,
        },
    ).all()
    return OrderCandidates(
        key=order.key,
        entity_ids=list(dict.fromkeys(row[0] for row in rows)),
        cutoff=rows[-1][1] if len(rows) == window else None,
        descending=order.direction == "desc",
    )


#: The most owners (Main, each merged member, the selected branch) a name scan
#: reads apart; a project with more merged branches reads its page unrestricted.
MAX_OWNER_ARMS = 16


@dataclass(frozen=True)
class OwnerArms:
    """The owners of the rows an entity read can see, as one ``WHERE`` arm each."""

    arms: tuple[str, ...]
    params: Mapping[str, Any]


def owner_arms(session: Session, *, params: Mapping[str, Any]) -> OwnerArms | None:
    """One arm per owner of Main's rows, plus the selected branch's own.

    Under one ``OR`` over the owners no index delivers the name order, so a page
    sorts every row of the type. Each arm is its own equality on the branch
    label, which the planner sizes from that label's statistics and walks in
    name order from the index. ``None`` when there are too many owners to read
    apart.
    """

    members = sorted(
        session.execute(
            text(f"{MAIN_MEMBER_BRANCHES_SQL} AND main_member.project_id = :project_id"),
            {"project_id": params["project_id"]},
        )
        .scalars()
        .all()
    )
    selected = params.get("current_project_branch_id")
    owners = [*members, *([selected] if selected is not None and selected not in members else [])]
    if len(owners) + 1 > MAX_OWNER_ARMS:
        return None
    arms = [main_arms_sql(None, table="entities")[0]]
    arm_params: dict[str, Any] = {}
    for index, owner in enumerate(owners):
        arms.append(branch_owned_sql(None, param=f"owner_{index}", table="entities"))
        arm_params[f"owner_{index}"] = owner
    return OwnerArms(arms=tuple(arms), params=arm_params)


def _name_rows(
    session: Session,
    order: EntityOrder,
    *,
    owners: OwnerArms,
    params: Mapping[str, Any],
    window: int,
    after_sql: str = "",
    after_params: Mapping[str, Any] | None = None,
) -> list[Any]:
    """The first ``window`` ``(id, name)`` rows in name order past ``after_sql``.

    Each owner's rows are read apart, each from its own ordered index, then
    merged: a name-ordered scan of one type stops after ``window`` rows however
    many entities the type has.
    """

    direction = direction_sql(order)
    scans = [
        f"""(SELECT id AS entity_id, canonical_name AS sort_value
        FROM entities
        WHERE project_id = :project_id AND archived_at IS NULL
          AND {arm}
          AND (CAST(:entity_type AS text) IS NULL OR entity_type = :entity_type)
          {after_sql}
        ORDER BY canonical_name {direction}, id
        LIMIT :candidate_window)"""
        for arm in owners.arms
    ]
    return list(
        session.execute(
            text(
                f"""
                SELECT entity_id, sort_value
                FROM ({" UNION ALL ".join(scans)}) candidate
                ORDER BY sort_value {direction}, entity_id
                LIMIT :candidate_window
                """
            ),
            {
                "project_id": params["project_id"],
                "entity_type": params.get("entity_type"),
                "candidate_window": window,
                **owners.params,
                **(after_params or {}),
            },
        ).all()
    )


def _name_candidates(
    session: Session,
    order: EntityOrder,
    *,
    params: Mapping[str, Any],
    rows_needed: int,
    after: Any | None,
) -> OrderCandidates | None:
    """The entities holding the first names, read from the project's name indexes.

    A page ordered by name over a large type is otherwise planned as a bitmap
    scan of every entity of the type plus a top-N sort (15 s cold for 340,000
    people), because the planner cannot see how much of the branch arm a merged
    member holds. Reading the first names of each owner apart, each from its own
    ordered index, names the same rows in milliseconds. Type, archive and
    project bound the scan; every other guard is the page query's.
    """

    if rows_needed > MAX_NAME_CANDIDATE_ROWS:
        return None
    owners = owner_arms(session, params=params)
    if owners is None:
        return None
    window = rows_needed * 2 + 64
    bound = ("<=" if order.direction == "desc" else ">=") if after is not None else None
    rows = _name_rows(
        session,
        order,
        owners=owners,
        params=params,
        window=window,
        after_sql=f"AND canonical_name {bound} :candidate_after" if bound else "",
        after_params={"candidate_after": after} if bound else None,
    )
    return OrderCandidates(
        key=order.key,
        entity_ids=list(dict.fromkeys(row[0] for row in rows)),
        cutoff=rows[-1][1] if len(rows) == window else None,
        descending=order.direction == "desc",
        exhaustive=len(rows) < window,
    )


def name_walk(
    session: Session,
    order: EntityOrder,
    *,
    owners: OwnerArms,
    params: Mapping[str, Any],
    size: int,
    past: tuple[uuid.UUID, str] | None = None,
) -> list[tuple[uuid.UUID, str]]:
    """The next ``size`` ``(id, name)`` of a type in name order, strictly past ``past``.

    ``past`` is the ``(id, name)`` of the last row already walked. The rows are
    not filtered for visibility: they are the order's raw sequence, in exactly the
    order the page query sorts by (name, then id), for a caller that checks each
    one against the full guards itself.
    """

    if order.kind != "builtin" or order.key != "name":
        raise ValueError("A name walk needs a name order")
    past_sql, past_params = "", None
    if past is not None:
        entity_id, name = past
        if order.direction == "desc":
            past_sql = (
                "AND canonical_name <= :past_name "
                "AND (canonical_name < :past_name OR id > :past_id)"
            )
        else:
            past_sql = (
                "AND canonical_name >= :past_name "
                "AND (canonical_name > :past_name OR id > :past_id)"
            )
        past_params = {"past_name": name, "past_id": entity_id}
    rows = _name_rows(
        session,
        order,
        owners=owners,
        params=params,
        window=size,
        after_sql=past_sql,
        after_params=past_params,
    )
    return [(row[0], row[1]) for row in rows]


__all__ = [
    "MAX_CANDIDATE_ROWS",
    "MAX_NAME_CANDIDATE_ROWS",
    "OrderCandidates",
    "OwnerArms",
    "name_walk",
    "order_candidates",
    "owner_arms",
]
