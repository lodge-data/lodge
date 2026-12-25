"""After a merge, Main shows exactly what the branch showed (release gate).

One branch build (``scenario.py``) is captured through the app's endpoints as
the branch, merged by the worker path, and captured again as Main. Each
surface group is a subtest, so one failing group does not hide another; the
Library's freshness columns (last materialized, staleness) are compared too.
"""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import text
from sqlmodel import Session, col, func, select

from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.project_main_members import ProjectMainMember
from backend.modules.project_branches.main_references import unresolved_main_references
from backend.tests.acceptance.branches.views import differences, normalized

SURFACE_GROUPS = {
    "entity detail": ("/detail",),
    "relationships (physical and bundled)": ("/relationships",),
    "time series and timeline": ("/timeseries", "/points", "/timeline"),
    "lineage": ("/lineage", "box_lineage"),
    "library": ("workspace", "entity_facets", "entity_page", "entity_search"),
    "datatables and files": ("tables", "_table", "file"),
}


def _surfaces(view: dict, patterns: tuple[str, ...]) -> list[str]:
    return sorted(
        key
        for key in view
        if any(key.endswith(pattern) or key.startswith(pattern) for pattern in patterns)
    )


def test_main_reads_equal_branch_reads(
    views: SimpleNamespace, db_session: Session, subtests
) -> None:
    with subtests.test(msg="every captured surface is compared"):
        grouped = {
            key for patterns in SURFACE_GROUPS.values() for key in _surfaces(views.branch, patterns)
        }
        assert grouped == set(views.branch), sorted(set(views.branch) - grouped)
    with subtests.test(msg="the branch view holds the scenario"):
        _assert_branch_view_is_not_vacuous(views, db_session)
    with subtests.test(msg="the merge was layered"):
        _assert_layered(views, db_session)
    with subtests.test(msg="every Main reference resolves on Main"):
        problems = unresolved_main_references(db_session)
        assert not problems, "\n".join(problems)
    for group, patterns in SURFACE_GROUPS.items():
        with subtests.test(msg=group):
            found = differences(views.branch, views.main, _surfaces(views.branch, patterns))
            assert not found, f"{group}: Main differs from the branch\n" + "\n".join(found[:40])
    with subtests.test(msg="library freshness"):
        scenario = views.scenario
        branch = normalized(views.raw_branch, scenario, branch=True, library_freshness=True)
        main = normalized(views.raw_main, scenario, branch=False, library_freshness=True)
        found = differences(branch, main, [key for key in branch if key.startswith("workspace")])
        assert not found, "\n".join(found[:40])


def _assert_branch_view_is_not_vacuous(views: SimpleNamespace, db_session: Session) -> None:
    """What the equality compares really holds the scenario's data."""

    branch, scenario = views.branch, views.scenario
    assert all(value["status"] == 200 for key, value in branch.items() if "/points" not in key)
    assert branch["player:Ada Lane/points"]["body"]["point_count"] == 2
    assert branch["team:Ducks/detail"]["body"]["properties"]["arena"] == "Autzen"
    wolverines = {
        (row["relationship_type"], row["entity_name"])
        for row in branch["team:Wolverines/relationships"]["body"]["relationships"]
    }
    assert ("rival_of", "Badgers") in wolverines
    assert ("plays_for", "Cy Park") in wolverines
    assert branch["team:Wolverines/timeline"]["body"]["total"] == 4
    facets = {row["name"]: row["count"] for row in branch["entity_facets"]["body"]["entity_types"]}
    assert facets == {"player": 6, "team": 3}
    archived = {row["display_name"] for row in branch["tables_archived"]["body"]}
    assert {"Scouting notes", "Draft scratch"} <= archived
    assert "Draft scratch" not in {row["display_name"] for row in branch["tables"]["body"]}
    assert branch["archived_file"]["body"]["archived_at"] is not None
    edges = branch["box_lineage"]["body"]["edges"]
    assert any(edge["downstream_id"] == str(scenario.scouting_table_id) for edge in edges)
    # plays_for exists only in bundles; rival_of and teammate_of are physical rows.
    assert db_session.scalar(
        select(func.count())
        .select_from(TabularRelationshipBundle)
        .where(col(TabularRelationshipBundle.mapping_id) == scenario.players_mapping_id)
    )
    physical = db_session.exec(
        select(EntityRelationship.relationship_type)
        .where(col(EntityRelationship.project_id) == scenario.project.id)
        .execution_options(include_all_project_branches=True)
    ).all()
    assert sorted(physical) == ["rival_of", "teammate_of"]


def _assert_layered(views: SimpleNamespace, db_session: Session) -> None:
    """Main reads the branch's rows by membership, not because they were relabelled."""

    scenario = views.scenario
    member = db_session.exec(
        select(ProjectMainMember).where(col(ProjectMainMember.branch_id) == scenario.branch.id)
    ).one()
    assert member.state == "member"
    labelled = db_session.execute(
        text("SELECT count(*) FROM entities WHERE project_branch_id = :branch"),
        {"branch": scenario.branch.id},
    ).scalar_one()
    assert labelled == len(scenario.players)
