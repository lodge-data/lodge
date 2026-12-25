"""The links access rules follow from a record, through the records in between.

A rule may read an organization's athletes through its invoices. What moves the
organization's access is then a link neither end of which is the athlete and
the organization together: the invoice linked to one, or to the other. This
follows each rule's own steps from the given records, over links that exist and
links that ended, so ``drift_causes`` can name the one that moved.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.permissions.data_access.rules import RelationshipStep
from backend.modules.permissions.view_as.drift_evidence import Evidence, _uuid

_LINK_MAIN = main_owned_sql(None, table="entity_relationships")
# A step that reaches more records than this is not followed further. What it
# would have named is then reported as not found, never guessed.
MOST_FOLLOWED = 5_000
MOST_LINKS = 20_000

Step = tuple[str, str]
Path = tuple[Step, ...]


@dataclass(frozen=True)
class Link:
    """One link as a step reads it, from the record it starts at to the one it reaches."""

    start: uuid.UUID
    reaches: uuid.UUID
    # When it ended, or when it was last written.
    evidence: Evidence
    # It ended, or was written, since the links were read from. False for one that merely exists.
    moved: bool
    # When a link that exists was first made; a sync also rewrites links it did not change.
    created: datetime | None = None

    def made(self) -> Evidence | None:
        """Its creation, which unlike a later write certainly changed what it links."""
        if self.created is None:
            return None
        return replace(self.evidence, at=self.created, rewritten=False)


@dataclass(frozen=True)
class FollowedLinks:
    paths: tuple[Path, ...] = ()
    links: dict[Step, dict[uuid.UUID, list[Link]]] = field(default_factory=dict)
    archived: dict[uuid.UUID, Evidence] = field(default_factory=dict)
    # Only what moved in this window counts as moved; None for all that was read.
    since: datetime | None = None
    until: datetime | None = None
    # Walks already made. The links are the same in every window, so windows share them.
    walks: dict[tuple[Path, uuid.UUID, uuid.UUID | None], list[Link]] = field(
        default_factory=dict, compare=False, repr=False
    )

    def within(self, since: datetime, until: datetime | None) -> FollowedLinks:
        """The same links, with only what moved in the narrower window counted as moved."""
        return replace(self, since=since, until=until)

    def _inside(self, item: Evidence) -> bool:
        return (self.since is None or item.at > self.since) and (
            self.until is None or item.at <= self.until
        )

    def _move(self, link: Link) -> Evidence | None:
        """What happened to this link in the window: made, else ended or written again."""
        if not link.moved:
            return None
        made = link.made()
        if made is not None and self._inside(made):
            return made
        return link.evidence if self._inside(link.evidence) else None

    def _on_path(self, path: Path, start: uuid.UUID, end: uuid.UUID | None) -> list[Link]:
        """The links of one path from ``start``, only those that lead to ``end`` when given."""
        known = self.walks.get((path, start, end))
        if known is None:
            known = self.walks[path, start, end] = self._walk(path, start, end)
        return known

    def _walk(self, path: Path, start: uuid.UUID, end: uuid.UUID | None) -> list[Link]:
        levels: list[list[Link]] = []
        at = {start}
        for step in path:
            starts = self.links.get(step, {})
            level = [link for record in at for link in starts.get(record, [])]
            levels.append(level)
            at = {link.reaches for link in level}
        if end is None:
            return [link for level in levels for link in level]
        kept: list[Link] = []
        wanted = {end}
        for level in reversed(levels):
            leading = [link for link in level if link.reaches in wanted]
            kept += leading
            wanted = {link.start for link in leading}
        return kept

    def reached(self, start: uuid.UUID) -> set[uuid.UUID]:
        """Every record the rules reach from ``start``, itself included."""
        return {start} | {
            link.reaches for path in self.paths for link in self._on_path(path, start, None)
        }

    def moved(
        self, start: uuid.UUID, end: uuid.UUID | None, ended: bool, *, certain: bool = False
    ) -> Evidence | None:
        """The latest link or record between them that ended, or the latest link made.

        ``certain`` leaves out links a sync may only have rewritten.
        """
        between = [link for path in self.paths for link in self._on_path(path, start, end)]
        wanted = "link_removed" if ended else "link_added"
        found = [
            item
            for link in between
            if link.evidence.change == wanted and (item := self._move(link)) is not None
        ]
        if ended:
            found += [
                item
                for link in between
                if (item := self.archived.get(link.reaches)) is not None and self._inside(item)
            ]
        return max(
            (item for item in found if not (certain and item.rewritten)),
            key=lambda item: (not item.rewritten, item.at),
            default=None,
        )

    def evidence(self) -> list[Evidence]:
        """Everything here that can be named as a move, in any window."""
        return [
            item
            for starts in self.links.values()
            for found in starts.values()
            for link in found
            if link.moved
            for item in (link.evidence, link.made())
            if item is not None
        ] + list(self.archived.values())


def _ends(step: Step) -> tuple[str, str]:
    """The columns a step starts from and reaches."""
    outgoing = step[1] == "outgoing"
    return ("from", "to") if outgoing else ("to", "from")


def _load(
    session: Session, project_id: uuid.UUID, step: Step, starts: set[uuid.UUID], since: datetime
) -> list[Link] | None:
    """Links of one step from these records that exist or ended since; None when too many."""
    near, far = _ends(step)
    params = {
        "p": project_id,
        "type": step[0],
        "ids": sorted(str(value) for value in starts),
        "most": MOST_LINKS + 1,
    }
    live = session.execute(
        text(
            f"SELECT {near}_entity_id AS near, {far}_entity_id AS far, created_at, "
            "greatest(created_at, updated_at) AS made_at, "
            "properties -> '_tabular' ->> 'mapping_id' AS mapping_id, "
            "properties -> '_tabular' ->> 'row_key' AS row_key "
            f"FROM ontology_relationship_edges WHERE project_id = :p AND {_LINK_MAIN} "
            f"AND relationship_type = :type AND {near}_entity_id = ANY(CAST(:ids AS uuid[])) "
            "AND (valid_to IS NULL OR valid_to >= now()) LIMIT :most"
        ),
        params,
    ).all()
    gone = session.execute(
        text(
            f"SELECT {near}_id AS near, {far}_id AS far, observed_at, source, actor "
            "FROM lodge_private.access_change_evidence "
            f"WHERE project_id = :p AND {_LINK_MAIN} AND change = 'link_removed' "
            "AND observed_at > :since AND relationship_type = :type "
            "AND record_ids && CAST(:ids AS uuid[]) "
            f"AND {near}_id = ANY(CAST(:ids AS uuid[])) LIMIT :most"
        ),
        {**params, "since": since},
    ).all()
    if len(live) > MOST_LINKS or len(gone) > MOST_LINKS:
        return None
    standing = {(row.near, row.far) for row in live}
    removed = {(row.near, row.far) for row in gone}

    def evidence(change: str, row, at: datetime, mapping_id, row_key, **more) -> Evidence:
        start, reaches = (row.near, row.far) if near == "from" else (row.far, row.near)
        return Evidence(
            change=change,
            at=at,
            record_ids=(start, reaches),
            relationship_type=step[0],
            from_id=start,
            to_id=reaches,
            mapping_id=_uuid(mapping_id),
            row_key=row_key,
            **more,
        )

    found = [
        Link(
            row.near,
            row.far,
            evidence("link_added", row, row.made_at, row.mapping_id, row.row_key, rewritten=True),
            # Removed and made again in the window: rewritten, so nothing moved.
            moved=row.made_at > since and (row.near, row.far) not in removed,
            created=row.created_at,
        )
        for row in live
    ]
    found += [
        Link(
            row.near,
            row.far,
            evidence(
                "link_removed",
                row,
                row.observed_at,
                (row.source or {}).get("mapping_id"),
                (row.source or {}).get("row_key"),
                actor=row.actor,
            ),
            moved=True,
        )
        for row in gone
        if (row.near, row.far) not in standing
    ]
    return found


def _archived(
    session: Session, project_id: uuid.UUID, records: set[uuid.UUID], since: datetime
) -> dict[uuid.UUID, Evidence]:
    """Records on the way that were archived since, and still are."""
    if not records:
        return {}
    rows = session.execute(
        text(
            "SELECT e.id, a.observed_at, a.source, a.actor "
            "FROM lodge_private.access_change_evidence a JOIN entities e "
            "ON e.id = a.record_ids[1] AND e.project_id = a.project_id "
            f"WHERE a.project_id = :p AND {main_owned_sql('a', table='entity_relationships')} "
            "AND a.change = 'record_archived' AND a.observed_at > :since "
            "AND a.record_ids && CAST(:ids AS uuid[]) AND e.archived_at IS NOT NULL "
            "ORDER BY a.observed_at"
        ),
        {"p": project_id, "since": since, "ids": sorted(str(value) for value in records)},
    ).all()
    return {
        row.id: Evidence(
            change="record_archived",
            at=row.observed_at,
            record_ids=(row.id,),
            mapping_id=_uuid((row.source or {}).get("mapping_id")),
            actor=row.actor,
            name=(row.source or {}).get("name"),
        )
        for row in rows
    }


def follow(
    session: Session,
    project_id: uuid.UUID,
    paths: Iterable[tuple[RelationshipStep, ...]],
    records: set[uuid.UUID],
    since: datetime,
) -> FollowedLinks:
    """The links these rule paths follow from ``records``, one read per step and level."""
    steps = {
        tuple((step.relationship_type, step.direction) for step in path)
        for path in paths
        if all(step.domain == "entity" for step in path)
    }
    links: dict[Step, dict[uuid.UUID, list[Link]]] = defaultdict(dict)
    reached: set[uuid.UUID] = set()
    kept: list[Path] = []
    for path in sorted(steps):
        at = set(records)
        whole = True
        for step in path:
            missing = at - links[step].keys()
            if len(at) > MOST_FOLLOWED:
                whole = False
                break
            if missing:
                loaded = _load(session, project_id, step, missing, since)
                if loaded is None:
                    whole = False
                    break
                links[step].update({record: [] for record in missing})
                for link in loaded:
                    links[step][link.start].append(link)
            at = {link.reaches for record in at for link in links[step][record]}
            reached |= at
        if whole:
            kept.append(path)
    return FollowedLinks(tuple(kept), dict(links), _archived(session, project_id, reached, since))


__all__ = ["FollowedLinks", "Link", "follow"]
