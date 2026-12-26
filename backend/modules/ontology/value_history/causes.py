"""What made a stored value change: the run, the source version it read, and
what changed upstream of that version.

A tabular mapping run reads one version of its source table. That version
differs from the one the mapping's previous run read because something
upstream changed in between: a synced spreadsheet, an edited transform, or the
mapping itself. This module names each of those, for one reader: an asset the
reader may not see is never named or counted; the answer says only that
something was withheld.
"""

from __future__ import annotations

import uuid
from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import load_only
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.assets.versions import AssetVersion
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.models.transforms.storage import Transform
from backend.modules.assets import AssetKind
from backend.modules.ontology.value_history.branch_lineage import inherited, unhooked
from backend.modules.public_apps.value_source import Ref, admitted_refs

#: How far upstream of a source table producers are followed.
MAX_UPSTREAM_DEPTH = 6
#: The most upstream tables one cause walks; a larger graph is reported as cut short.
MAX_UPSTREAM_TABLES = 300
#: A record written or removed this long after its run finished is not that run's doing.
RUN_SLACK = timedelta(seconds=90)
COMPLETED = "completed"


def utc(moment: datetime | None) -> datetime | None:
    """Stored times are UTC; some columns keep them without a zone."""

    if moment is None:
        return None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def at(moment: datetime) -> datetime:
    """A non-null stored time, in UTC."""

    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


@dataclass
class Viewer:
    """Who the history is read for.

    ``projects`` are the projects whose assets may be named. ``names_people``
    is false for a published app's guests, who see that a person acted but
    not who. ``reads_tables`` says whether source rows may be read at all.
    """

    projects: frozenset[uuid.UUID]
    names_people: bool
    reads_tables: bool
    _seen: dict[Ref, bool] = field(default_factory=dict)

    def sees(self, session: Session, refs: Iterable[Ref]) -> set[Ref]:
        wanted = [ref for ref in dict.fromkeys(refs) if ref not in self._seen]
        if wanted:
            admitted = admitted_refs(session, self.projects, wanted)
            for ref in wanted:
                self._seen[ref] = ref in admitted
        return {ref for ref in refs if self._seen.get(ref)}


def people(
    session: Session, viewer: Viewer, ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, dict]:
    """Each acting person as ``{"id", "name"}``; a guest sees neither."""

    unique = {user_id for user_id in ids if user_id is not None}
    if not unique:
        return {}
    if not viewer.names_people:
        return {user_id: {"id": None, "name": None} for user_id in unique}
    rows = session.exec(
        select(User.id, User.display_name).where(col(User.id).in_(list(unique)))
    ).all()
    named = {row[0]: row[1] for row in rows}
    return {user_id: {"id": str(user_id), "name": named.get(user_id)} for user_id in unique}


@dataclass(frozen=True)
class RunWindow:
    run: TabularOntologyMaterializationRun
    previous: TabularOntologyMaterializationRun | None


class MappingRuns:
    """The completed runs of some mappings, to place a moment in the run that made it."""

    def __init__(self, session: Session, mapping_ids: Iterable[uuid.UUID], since: datetime | None):
        ids = list(dict.fromkeys(mapping_ids))
        self._runs: dict[uuid.UUID, list[TabularOntologyMaterializationRun]] = {i: [] for i in ids}
        if not ids:
            return
        # Runs are branch-exact; a branch's records began as Main's, made by Main's runs.
        # A frequently synced mapping has thousands of runs, each with large result
        # documents; placing a moment needs only these columns.
        Run = TabularOntologyMaterializationRun
        statement = (
            select(Run)
            .options(
                load_only(
                    col(Run.id),
                    col(Run.mapping_id),
                    col(Run.datatable_id),
                    col(Run.source_transaction_id),
                    col(Run.actor_id),
                    col(Run.started_at),
                    col(Run.completed_at),
                )
            )
            .where(
                col(Run.mapping_id).in_(ids),
                col(Run.status) == COMPLETED,
                inherited(Run),
            )
        )
        if since is not None:
            # One run before the window too: it is the previous run of the first one in it.
            statement = statement.where(
                col(TabularOntologyMaterializationRun.started_at)
                >= since.replace(tzinfo=None) - timedelta(days=60)
            )
        for run in session.exec(
            unhooked(statement.order_by(col(TabularOntologyMaterializationRun.started_at)))
        ):
            self._runs[run.mapping_id].append(run)
        self._starts = {
            mapping: [at(run.started_at) for run in runs] for mapping, runs in self._runs.items()
        }

    def at(self, mapping_id: uuid.UUID | None, moment: datetime) -> RunWindow | None:
        """The run of ``mapping_id`` that was running at ``moment``, if any."""

        if mapping_id is None or mapping_id not in self._runs:
            return None
        runs = self._runs[mapping_id]
        index = bisect_right(self._starts[mapping_id], moment) - 1
        if index < 0:
            return None
        run = runs[index]
        finished = utc(run.completed_at)
        if finished is None or moment > finished + RUN_SLACK:
            return None
        return RunWindow(run, runs[index - 1] if index > 0 else None)


class Causes:
    """Describes runs once each, for one reader."""

    def __init__(self, session: Session, viewer: Viewer):
        self.session = session
        self.viewer = viewer
        self._described: dict[uuid.UUID, dict[str, Any]] = {}
        self._walked: dict[uuid.UUID, tuple[list[Transform], list[uuid.UUID], bool]] = {}

    def mapping_run(self, window: RunWindow) -> dict[str, Any]:
        run = window.run
        if run.id not in self._described:
            self._described[run.id] = self._describe(run, window.previous)
        return self._described[run.id]

    def _describe(
        self,
        run: TabularOntologyMaterializationRun,
        previous: TabularOntologyMaterializationRun | None,
    ) -> dict[str, Any]:
        session, viewer = self.session, self.viewer
        mapping = session.get(TabularOntologyMapping, run.mapping_id)
        table = session.get(DataTable, run.datatable_id)
        seen = viewer.sees(
            session,
            [
                (AssetKind.TABULAR_ONTOLOGY_MAPPING, run.mapping_id),
                (AssetKind.DATATABLE, run.datatable_id),
            ],
        )
        version = (
            session.get(DataTableTransaction, run.source_transaction_id)
            if run.source_transaction_id
            else None
        )
        earlier = (
            session.get(DataTableTransaction, previous.source_transaction_id)
            if previous is not None and previous.source_transaction_id
            else None
        )
        actor = people(session, viewer, [run.actor_id]).get(run.actor_id) if run.actor_id else None
        mapping_seen = (
            mapping is not None and (AssetKind.TABULAR_ONTOLOGY_MAPPING, mapping.id) in seen
        )
        table_seen = table is not None and (AssetKind.DATATABLE, table.id) in seen
        edited = (
            mapping is not None
            and previous is not None
            and at(previous.started_at) < at(mapping.updated_at) <= at(run.started_at)
        )
        same_version = earlier is not None and version is not None and earlier.id == version.id
        upstream = (
            self._upstream(table, utc(earlier.committed_at), utc(version.committed_at))
            if table is not None
            and earlier is not None
            and version is not None
            and not same_version
            else {"edits": [], "changed_inputs": [], "withheld": False, "cut_short": False}
        )
        return {
            "kind": "mapping_run",
            "run_id": str(run.id),
            "at": utc(run.completed_at),
            "triggered_by": actor,
            "mapping": (
                {
                    "id": str(mapping.id),
                    "name": mapping.name,
                    "version": mapping.version,
                    "edited_at": utc(mapping.updated_at) if edited else None,
                }
                if mapping is not None and mapping_seen
                else None
            ),
            "source": (
                {
                    "table_id": str(table.id),
                    "name": table.display_name,
                    "transaction_id": str(version.id) if version else None,
                    "committed_at": utc(version.committed_at) if version else None,
                    "row_count": version.row_count if version else None,
                    "previous_committed_at": utc(earlier.committed_at) if earlier else None,
                    "previous_row_count": earlier.row_count if earlier else None,
                    "same_version": same_version,
                    "first_read": previous is None,
                }
                if table is not None and table_seen
                else None
            ),
            **upstream,
        }

    def _upstream(
        self, table: DataTable, after: datetime | None, until: datetime | None
    ) -> dict[str, Any]:
        """Transform edits and synced-table changes upstream of ``table`` in ``(after, until]``."""

        session = self.session
        producers, leaves, cut_short = self._producers(table.id)
        edits = self._edits(producers, after, until)
        changed = self._changed_inputs(leaves, after, until)
        refs: list[Ref] = [(AssetKind.TRANSFORM, uuid.UUID(edit["id"])) for edit in edits]
        refs += [(AssetKind.DATATABLE, uuid.UUID(item["table_id"])) for item in changed]
        seen = self.viewer.sees(session, refs)
        shown_edits = [e for e in edits if (AssetKind.TRANSFORM, uuid.UUID(e["id"])) in seen]
        shown_changed = [
            c for c in changed if (AssetKind.DATATABLE, uuid.UUID(c["table_id"])) in seen
        ]
        return {
            "edits": shown_edits,
            "changed_inputs": shown_changed,
            # Whether, never how many: the count of hidden assets is not the reader's to know.
            "withheld": len(shown_edits) < len(edits) or len(shown_changed) < len(changed),
            "cut_short": cut_short,
        }

    def _producers(self, table_id: uuid.UUID) -> tuple[list[Transform], list[uuid.UUID], bool]:
        """The transforms and source tables upstream of ``table_id``, walked once per reader.

        One page of history describes many runs of the same table; the walk does
        not depend on the run.
        """

        if table_id in self._walked:
            return self._walked[table_id]
        session = self.session
        producers: dict[uuid.UUID, Transform] = {}
        leaves: set[uuid.UUID] = set()
        frontier = {table_id}
        walked: set[uuid.UUID] = set()
        cut_short = False
        for _depth in range(MAX_UPSTREAM_DEPTH):
            frontier -= walked
            if not frontier:
                break
            if len(walked) + len(frontier) > MAX_UPSTREAM_TABLES:
                cut_short = True
                break
            walked |= frontier
            made = session.exec(
                select(Transform).where(
                    col(Transform.output_asset_id).in_(list(frontier)),
                    col(Transform.archived_at).is_(None),
                )
            ).all()
            produced = {transform.output_asset_id for transform in made}
            leaves |= frontier - produced
            next_frontier: set[uuid.UUID] = set()
            for transform in made:
                producers[transform.id] = transform
                for item in transform.inputs or []:
                    if isinstance(item, dict) and item.get("kind") == AssetKind.DATATABLE.value:
                        try:
                            next_frontier.add(uuid.UUID(str(item.get("id"))))
                        except ValueError:
                            continue
            frontier = next_frontier
        else:
            cut_short = cut_short or bool(frontier - walked)
        leaves.discard(table_id)
        self._walked[table_id] = (list(producers.values()), list(leaves), cut_short)
        return self._walked[table_id]

    def _edits(
        self, transforms: list[Transform], after: datetime | None, until: datetime | None
    ) -> list[dict[str, Any]]:
        if not transforms or after is None or until is None:
            return []
        by_id = {transform.id: transform for transform in transforms}
        versions = self.session.exec(
            select(AssetVersion)
            .where(
                col(AssetVersion.asset_kind) == AssetKind.TRANSFORM.value,
                col(AssetVersion.asset_id).in_(list(by_id)),
                col(AssetVersion.created_at) > after,
                col(AssetVersion.created_at) <= until,
            )
            .order_by(col(AssetVersion.created_at))
        ).all()
        named = people(self.session, self.viewer, [version.created_by for version in versions])
        return [
            {
                "kind": "transform",
                "id": str(version.asset_id),
                "name": by_id[version.asset_id].display_name,
                "version": version.version_number,
                "edited_at": utc(version.created_at),
                "edited_by": named.get(version.created_by) if version.created_by else None,
            }
            for version in versions
        ]

    def _changed_inputs(
        self, tables: list[uuid.UUID], after: datetime | None, until: datetime | None
    ) -> list[dict[str, Any]]:
        """The input tables whose content changed in the window, with their last change."""

        if not tables or after is None or until is None:
            return []
        Tx = DataTableTransaction
        in_window = self.session.exec(
            select(
                col(Tx.datatable_id), col(Tx.content_fingerprint), func.max(col(Tx.committed_at))
            )
            .where(
                col(Tx.datatable_id).in_(tables),
                col(Tx.committed_at) > after,
                col(Tx.committed_at) <= until,
            )
            .group_by(col(Tx.datatable_id), col(Tx.content_fingerprint))
        ).all()
        if not in_window:
            return []
        touched = list({row[0] for row in in_window})
        before = self.session.exec(
            select(col(Tx.datatable_id), col(Tx.content_fingerprint))
            .distinct(col(Tx.datatable_id))
            .where(col(Tx.datatable_id).in_(touched), col(Tx.committed_at) <= after)
            .order_by(col(Tx.datatable_id), col(Tx.committed_at).desc())
        ).all()
        prior = {row[0]: row[1] for row in before}
        latest: dict[uuid.UUID, datetime] = {}
        for table_id, fingerprint, committed in in_window:
            # A re-sync that stored identical content changed nothing.
            if fingerprint is not None and fingerprint == prior.get(table_id):
                continue
            moment = utc(committed)
            if moment is not None and (table_id not in latest or moment > latest[table_id]):
                latest[table_id] = moment
        names = (
            {
                row[0]: row[1]
                for row in self.session.exec(
                    select(DataTable.id, DataTable.display_name).where(
                        col(DataTable.id).in_(list(latest))
                    )
                ).all()
            }
            if latest
            else {}
        )
        return [
            {"table_id": str(table_id), "name": names.get(table_id), "changed_at": moment}
            for table_id, moment in sorted(latest.items(), key=lambda item: item[1], reverse=True)
        ]


__all__ = ["at", "Causes", "MappingRuns", "RunWindow", "Viewer", "people", "utc"]
