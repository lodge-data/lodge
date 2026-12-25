"""References to copy-on-write working copies, re-pointed at their Main rows.

A merge applies a committed working copy's edit to its logical Main row and
moves the copy to the residual branch (``merge_layered_batches``), so every row
the member keeps must name the Main row, never the copy. The flip plans two
maps from the ledger of the branch and its residual branch, covering every
working copy whose logical row Main owns, committed or not (an uncommitted
copy's edit stays behind, but a committed reference to it still means the Main
row):

- ``ENTITY_REMAP`` and ``RELATIONSHIP_REMAP``: ``working_id -> logical_id``.

and then re-points, in the flip transaction (a failed flip rolls it back with
everything else, so nothing needs a restore):

- relationship endpoints and their contributions' endpoints;
- lineage edges and provenance units (committed copies of any kind, ``COPIES``);
- relationship bundles: ``source_entity_id`` and the ``target_entity_ids`` and
  ``relationship_ids`` arrays, element by element in array order (the arrays
  are parallel), found through their GIN indexes;
- network workspace members (promoted per change later in the flip), keeping
  one row where a workspace holds both the Main row and its copy;
- a promoted resolution chain's memberships (``remap_revision_memberships``),
  where the chain may already hold a row for the Main row: that pre-copy
  decision is superseded by the copy's and deleted first, so
  ``(revision_id, member_entity_id)`` stays unique. The head's persisted
  effective set is rebuilt from them (``merge_graph_revisions``).

Every statement matches only rows that name a working copy, so re-running it,
or running it when nothing names one, writes nothing.

The other references are re-pointed where they are promoted: facts of
committed copies by the pre-flip rebase (``merge_layered_plan.REBASED_FACTS``,
every fact column that follows an entity or relationship; undone by the
restore), graph edits'
endpoints (``merge_layered_recheck``), operation-run targets
(``merge_operation_runs``) and site-model children (``merge_authored``).
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_text_rows
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.project_branches import ProjectBranchMergeRun
from backend.modules.assets import model_for
from backend.modules.project_branches.merge_entries import MergeCommitEntry
from backend.modules.project_branches.merge_input_writes import merge_input_actor, merge_input_write
from backend.modules.project_branches.merge_layered_plan import uuid_array
from backend.modules.project_branches.merge_layered_progress import StatementDone, rowcount
from backend.modules.project_branches.merge_layered_recheck import ENTITY_REMAP
from backend.modules.project_branches.merge_layered_timeseries import COPIES

RELATIONSHIP_REMAP = "_layered_merge_relationship_remap"
_REMAPS = {
    "entity": (ENTITY_REMAP, "entities"),
    "relationship": (RELATIONSHIP_REMAP, "entity_relationships"),
}


def plan_remaps(
    session: Session,
    branch_id: uuid.UUID,
    residual_id: uuid.UUID,
    copies: list[MergeCommitEntry],
) -> None:
    """Temp tables: committed working copies, and every working copy's Main row per kind."""

    session.execute(text(f"DROP TABLE IF EXISTS {COPIES}"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {COPIES} (kind text NOT NULL, working_id uuid NOT NULL, "
            "logical_id uuid NOT NULL, PRIMARY KEY (kind, working_id)) ON COMMIT DROP"
        )
    )
    copy_insert_text_rows(
        session,
        table_name=COPIES,
        column_names=["kind", "working_id", "logical_id"],
        rows=[(c.resource_kind, c.resource_id, c.logical_resource_id) for c in copies],
    )
    session.execute(text(f"CREATE INDEX ON {COPIES} (kind, logical_id)"))
    session.execute(text(f"ANALYZE {COPIES}"))
    for kind in _REMAPS:
        create_remap(session, kind, [branch_id, residual_id])


def create_remap(
    session: Session,
    kind: str,
    branch_ids: list[uuid.UUID | None],
    *,
    on_commit_drop: bool = True,
) -> str:
    """``working_id -> logical_id`` for every working copy of ``kind`` whose Main row
    Main owns, from the ledgers of ``branch_ids`` (a member and its residual
    branch); returns the temp table's name.

    ``entity`` and ``relationship`` fill ``ENTITY_REMAP`` and
    ``RELATIONSHIP_REMAP``; any other asset kind gets its own table, named by
    ``remap_table``. The flip's maps drop at its commit; a caller that commits
    between batches (the resolution-history repair) keeps its map for the
    session.
    """

    remap, table = _REMAPS.get(kind) or (remap_table(kind), str(model_for(kind).__table__.name))  # type: ignore[attr-defined]
    session.execute(text(f"DROP TABLE IF EXISTS {remap}"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {remap} {'ON COMMIT DROP ' if on_commit_drop else ''}AS "
            "SELECT DISTINCT change.resource_id AS working_id, "
            "change.logical_resource_id AS logical_id FROM project_branch_changes change "
            f"JOIN {table} main ON main.id = change.logical_resource_id "
            "AND main.project_id = change.project_id "
            "AND main.tenant_id IS NOT DISTINCT FROM change.tenant_id "
            f"AND {main_owned_sql('main', table=table)} "
            "WHERE change.branch_id = ANY(:branches) AND change.resource_kind = :kind "
            "AND change.resource_id <> change.logical_resource_id "
            "AND change.change_type <> 'deleted'"
        ).bindparams(uuid_array("branches")),
        {"branches": [branch for branch in branch_ids if branch is not None], "kind": kind},
    )
    session.execute(text(f"CREATE UNIQUE INDEX ON {remap} (working_id)"))
    session.execute(text(f"ANALYZE {remap}"))
    return remap


def remap_table(kind: str) -> str:
    """The temp table ``create_remap`` fills for ``kind``."""

    return _REMAPS[kind][0] if kind in _REMAPS else f"_layered_merge_{kind}_remap"


def remap_to_main_rows(
    session: Session,
    branch_id: uuid.UUID,
    done: StatementDone,
    *,
    run: ProjectBranchMergeRun | None = None,
) -> None:
    """Rows the member keeps name Main rows, not working copies."""

    params = {"branch": branch_id}
    for endpoint in ("from_entity_id", "to_entity_id"):
        contributions = session.execute(
            text(
                f"UPDATE ontology_relationship_contributions contribution "
                f"SET {endpoint} = remap.logical_id "
                f"FROM {ENTITY_REMAP} remap, entity_relationships relationship "
                "WHERE relationship.project_branch_id = :branch "
                "AND contribution.project_branch_id = :branch "
                "AND contribution.project_id = relationship.project_id "
                "AND contribution.tenant_id IS NOT DISTINCT FROM relationship.tenant_id "
                "AND contribution.relationship_id = relationship.id "
                f"AND relationship.{endpoint} = remap.working_id "
                f"AND contribution.{endpoint} = remap.working_id"
            ),
            params,
        )
        done(f"flip.remap.ontology_relationship_contributions.{endpoint}", rowcount(contributions))
        matched = (
            f"WHERE relationship.{endpoint} = remap.working_id "
            "AND relationship.project_branch_id = :branch"
        )
        targets = (
            session.scalars(
                text(
                    f"SELECT relationship.id FROM entity_relationships relationship, "
                    f"{ENTITY_REMAP} remap {matched}"
                ),
                params,
            ).all()
            if merge_input_actor(run) is not None
            else ()
        )
        with merge_input_write(session, run, "relationship", targets):
            relationships = session.execute(
                text(
                    f"UPDATE entity_relationships relationship SET {endpoint} = remap.logical_id "
                    f"FROM {ENTITY_REMAP} remap {matched}"
                ),
                params,
            )
        done(f"flip.remap.entity_relationships.{endpoint}", rowcount(relationships))
    for column, kind_column in (
        ("upstream_id", "upstream_kind"),
        ("downstream_id", "downstream_kind"),
    ):
        edges = session.execute(
            text(
                f"UPDATE asset_edges edge SET {column} = copy.logical_id FROM {COPIES} copy "
                f"WHERE edge.project_branch_id = :branch AND edge.{kind_column} = copy.kind "
                f"AND edge.{column} = copy.working_id"
            ),
            params,
        )
        done(f"flip.remap.asset_edges.{column}", rowcount(edges))
    units = session.execute(
        text(
            f"UPDATE asset_unit_provenance unit SET asset_id = copy.logical_id FROM {COPIES} copy "
            "WHERE unit.project_branch_id = :branch AND unit.asset_kind = copy.kind "
            "AND unit.asset_id = copy.working_id"
        ),
        params,
    )
    done("flip.remap.asset_unit_provenance.asset_id", rowcount(units))
    _remap_bundles(session, branch_id, done)
    # A network workspace holding both the Main row and its copy keeps one.
    twins = session.execute(
        text(
            f"DELETE FROM network_workspace_entities twin USING network_workspace_entities "
            f"member, {ENTITY_REMAP} remap WHERE member.project_branch_id = :branch "
            "AND member.entity_id = remap.working_id AND twin.workspace_id = member.workspace_id "
            "AND twin.entity_id = remap.logical_id AND twin.project_branch_id = :branch"
        ),
        params,
    )
    done("flip.remap.network_workspace_entities.superseded", rowcount(twins))
    members = session.execute(
        text(
            f"UPDATE network_workspace_entities member SET entity_id = remap.logical_id "
            f"FROM {ENTITY_REMAP} remap WHERE member.entity_id = remap.working_id "
            "AND member.project_branch_id = :branch"
        ),
        params,
    )
    done("flip.remap.network_workspace_entities.entity_id", rowcount(members))


def _remapped_array(column: str, remap: str) -> str:
    """SQL for ``bundle.<column>`` with every working-copy element replaced, order kept."""

    return (
        f"ARRAY(SELECT COALESCE(remap.logical_id, element.id) "
        f"FROM unnest(bundle.{column}) WITH ORDINALITY AS element(id, ordinal) "
        f"LEFT JOIN {remap} remap ON remap.working_id = element.id "
        "ORDER BY element.ordinal)"
    )


def _remap_bundles(session: Session, branch_id: uuid.UUID, done: StatementDone) -> None:
    params = {"branch": branch_id}
    source = session.execute(
        text(
            "UPDATE tabular_relationship_bundles bundle SET source_entity_id = remap.logical_id "
            f"FROM {ENTITY_REMAP} remap WHERE bundle.source_entity_id = remap.working_id "
            "AND bundle.project_branch_id = :branch"
        ),
        params,
    )
    done("flip.remap.tabular_relationship_bundles.source_entity_id", rowcount(source))
    for column, remap in (
        ("target_entity_ids", ENTITY_REMAP),
        ("relationship_ids", RELATIONSHIP_REMAP),
    ):
        # Driven by the working copies: one GIN containment probe per copy.
        result = session.execute(
            text(
                f"UPDATE tabular_relationship_bundles bundle "
                f"SET {column} = {_remapped_array(column, remap)} "
                "FROM (SELECT DISTINCT hit.branch_scope_id, hit.bundle_id "
                f"FROM {remap} copy JOIN tabular_relationship_bundles hit "
                f"ON hit.{column} @> ARRAY[copy.working_id] "
                "AND hit.project_branch_id = :branch) named "
                "WHERE bundle.branch_scope_id = named.branch_scope_id "
                "AND bundle.bundle_id = named.bundle_id"
            ),
            params,
        )
        done(f"flip.remap.tabular_relationship_bundles.{column}", rowcount(result))


def remap_revision_memberships(
    session: Session, revisions: list[uuid.UUID], done: StatementDone
) -> int:
    """A promoted resolution chain's memberships name Main rows, not entity working copies.

    Through ``(revision_id, member_entity_id)`` and
    ``(revision_id, canonical_entity_id)``, once per working copy. The head's
    persisted effective set is rebuilt from them when it is activated.
    """

    table = "entity_graph_revision_memberships"
    params = {"revisions": revisions}
    # The chain's row for the Main row is the decision the copy's replaced.
    deleted = rowcount(
        session.execute(
            text(
                f"DELETE FROM {table} twin USING {table} membership, {ENTITY_REMAP} remap "
                "WHERE membership.revision_id = ANY(:revisions) "
                "AND membership.member_entity_id = remap.working_id "
                "AND twin.revision_id = membership.revision_id "
                "AND twin.member_entity_id = remap.logical_id"
            ).bindparams(uuid_array("revisions")),
            params,
        )
    )
    done(f"flip.remap.{table}.superseded", deleted)
    written = deleted
    for column in ("member_entity_id", "canonical_entity_id"):
        result = rowcount(
            session.execute(
                text(
                    f"UPDATE {table} membership SET {column} = remap.logical_id "
                    f"FROM {ENTITY_REMAP} remap WHERE membership.revision_id = ANY(:revisions) "
                    f"AND membership.{column} = remap.working_id"
                ).bindparams(uuid_array("revisions")),
                params,
            )
        )
        written += result
        done(f"flip.remap.{table}.{column}", result)
    return written


__all__ = [
    "create_remap",
    "remap_table",
    "RELATIONSHIP_REMAP",
    "plan_remaps",
    "remap_revision_memberships",
    "remap_to_main_rows",
]
