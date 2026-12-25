"""Merges whose branch resolved identities or pointed facts at a working copy.

Each variant builds the season scenario with one more twist, captures the
branch and Main views, and checks two things after the merge (subtests, each
held to the open bug it is expected to show, ``known_bug``):

- ``views``: every surface Main shows equals what the branch showed;
- ``references``: no Main-visible row names an entity or relationship id Main
  cannot see (``references.py``, discovered from the model metadata).

Variants:

- ``bundles_target_edited_entity``: the branch edits the Ducks (copy-on-write)
  before the Players mapping runs, so its ``plays_for`` bundles target the
  working copy.
- ``resolution_revision``: the branch resolves ``J. Smith`` into
  ``John Smith`` with an identity graph revision it creates and activates.
- ``resolution_into_edited_entity``: the branch edits the Ducks, ingests
  bundles that target them, and resolves a second record (``Oregon Ducks``)
  into the edited Ducks.
- ``edit_after_resolution``: the branch resolves ``Oregon Ducks`` into Main's
  Ducks, then edits the Ducks (copy-on-write).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import Session

from backend.modules.project_branches.main_references import unresolved_main_references
from backend.tests.acceptance.branches.expectations import known_bug
from backend.tests.acceptance.branches.views import differences

#: variant -> (build options, open bug holding back ``views``, and ``references``)
VARIANTS: dict[str, tuple[dict[str, Any], str | None, str | None]] = {
    # Merge remaps bundle targets and memberships to the Main row, graph
    # revisions reach Main with their branch, and a branch reads a working
    # copy's revision totals by the copy's and its Main row's ids.
    "bundles_target_edited_entity": ({"edit_before_ingest": True}, None, None),
    "resolution_revision": ({"dedup": "players"}, None, None),
    "resolution_into_edited_entity": (
        {"edit_before_ingest": True, "dedup": "into_edited"},
        None,
        None,
    ),
    "edit_after_resolution": ({"dedup": "then_edit"}, None, None),
}


@pytest.fixture(params=sorted(VARIANTS))
def variant(request: pytest.FixtureRequest) -> dict[str, Any]:
    return VARIANTS[request.param][0]


@pytest.fixture
def twist_views(views: SimpleNamespace) -> SimpleNamespace:
    """The views, once the branch is shown to hold what the variant built.

    A fixture, so a broken scenario errors instead of passing as a known bug.
    """

    branch, scenario = views.branch, views.scenario
    ducks = {
        (row["relationship_type"], row["entity_name"])
        for row in branch["team:Ducks/relationships"]["body"]["relationships"]
    }
    assert ("plays_for", "Dee Moss") in ducks
    if "Oregon Ducks" in scenario.teams:
        # Oregon Ducks' rivalry is the Ducks' once the revision resolves them.
        assert ("rival_of", "Wolverines") in ducks
    if scenario.revision_id and "Oregon Ducks" not in scenario.teams:
        assert branch["player:John Smith/detail"]["body"]["merged_record_count"] == 2
    return views


def test_merge_keeps_what_the_branch_showed(
    twist_views: SimpleNamespace,
    db_session: Session,
    request: pytest.FixtureRequest,
    subtests: Any,
) -> None:
    views = twist_views
    _options, views_bug, references_bug = VARIANTS[request.node.callspec.id]
    with subtests.test(msg="views"), known_bug(views_bug):
        found = differences(views.branch, views.main, sorted(views.branch))
        assert not found, "Main differs from the branch:\n" + "\n".join(found[:60])
    with subtests.test(msg="references"), known_bug(references_bug):
        problems = unresolved_main_references(db_session)
        assert not problems, "\n".join(problems)
