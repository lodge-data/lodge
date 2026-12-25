"""Branch-illegal writes must fail before the work, and stay reviewed.

Several failures shared a shape: an operation did all of
its work -- every promotion, every file of a long sync, every identity,
every row -- and then died at flush on a write the branch
guard was always going to refuse. The condition was knowable at second zero
in every case and depended on nothing the operation computed.

These contracts hold the two halves of the fix: preflight answers the
question up front, and the set of code paths that can write a Main-only
table stays small enough to review.
"""

from __future__ import annotations

import ast
import pathlib
import uuid

import pytest

from backend.core.ontology.branch_preflight import (
    branch_illegal_writes,
    branch_writes_permitted,
    preflight_branch_writes,
)
from backend.core.ontology.branch_scope import (
    BranchScopeViolation,
    selected_branch_scope,
)
from backend.core.project_branches.contract import (
    MAIN_ONLY_PROJECT_TABLES,
    SELF_WRITABLE_MAIN_ONLY_TABLES,
)

pytestmark = pytest.mark.unit

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]

#: Modules that may construct a Main-only model. Each is either Main-only
#: control plane that a branch never reaches, or guards itself. A new entry
#: here is a decision to review, which is the point: the failures this
#: contract exists to prevent all came from a write nobody knew was
#: Main-only until it ran.
MAIN_ONLY_WRITER_MODULES: dict[str, str] = {
    "backend/api/access/requests.py": "authorization control plane, Main-only by design",
    "backend/api/admin/communications/broadcast.py": "tenant-wide operator messaging",
    "backend/api/realtime/internal.py": "ephemeral collaboration control plane",
    "backend/core/ops/checkpoint.py": "preflights pipeline_runs and refuses inside a branch",
    "backend/modules/notifications/subscriptions.py": "per-user notification preference",
    "backend/modules/ontology/geo/raster_overlays.py": (
        "preflights geo_raster_overlays and refuses a publish inside a branch"
    ),
    "backend/modules/permissions/groups.py": "project authorization control plane",
    "backend/modules/permissions/members.py": "project authorization control plane",
    "backend/modules/project_branches/merge_membership.py": (
        "the governed merge writes the member and residual branch rows under promotion"
    ),
    "backend/modules/project_branches/service.py": "creates the branch row itself, from Main",
    "backend/modules/web_corpus/classifier.py": "corpus classification runs on Main",
    "backend/modules/web_corpus/sync.py": "corpus sync runs on Main",
    "backend/modules/web_corpus/table_sync.py": "corpus table sync runs on Main",
    "backend/modules/webhooks/service.py": "live outbound subscription, Main-only",
}

_MAIN_ONLY_MODEL_NAMES = frozenset(
    {
        "AccessRequest",
        "BroadcastMessage",
        "GeoRasterOverlay",
        "NotificationSubscription",
        "PipelineRun",
        "ProjectBranch",
        "ProjectGroupMember",
        "ProjectMember",
        "RealtimeConnection",
        "WebhookSubscription",
    }
)


def _modules_constructing_main_only_models() -> set[str]:
    found: set[str] = set()
    for path in (_REPO_ROOT / "backend").rglob("*.py"):
        parts = path.parts
        if "tests" in parts or "migrations" in parts or "models" in parts:
            continue
        try:
            tree = ast.parse(path.read_text())
        except SyntaxError:  # pragma: no cover - not our source
            continue
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in _MAIN_ONLY_MODEL_NAMES
            ):
                found.add(str(path.relative_to(_REPO_ROOT)))
                break
    return found


def test_main_only_writers_have_an_exact_reviewed_inventory() -> None:
    actual = _modules_constructing_main_only_models()
    expected = set(MAIN_ONLY_WRITER_MODULES)
    assert actual == expected, (
        "A Main-only table is written from a code path nobody reviewed. If it "
        "can run inside a branch it will do its whole job and then fail at "
        "flush. Preflight it, or record why it is Main-only here. "
        f"Unreviewed: {sorted(actual - expected)}; "
        f"stale policy: {sorted(expected - actual)}"
    )


def test_preflight_is_silent_on_main() -> None:
    preflight_branch_writes(operation="anything", writes=MAIN_ONLY_PROJECT_TABLES)
    assert branch_illegal_writes(MAIN_ONLY_PROJECT_TABLES) == []


def test_preflight_refuses_a_main_only_write_inside_a_branch() -> None:
    with selected_branch_scope(uuid.uuid4()):
        with pytest.raises(BranchScopeViolation) as excinfo:
            preflight_branch_writes(
                operation="Tabular ontology materialization",
                writes=("entities", "pipeline_runs"),
            )
    message = str(excinfo.value)
    # The operator has to learn which table and why, not just that something
    # was refused after an hour of work.
    assert "pipeline_runs" in message
    assert "Tabular ontology materialization" in message
    # The branch-scoped table in the same call is not the problem.
    assert "entities" not in message


def test_preflight_allows_branch_scoped_writes_inside_a_branch() -> None:
    with selected_branch_scope(uuid.uuid4()):
        preflight_branch_writes(
            operation="materialization",
            writes=("entities", "entity_relationships", "ontology_property_values"),
        )
        assert branch_writes_permitted(("entities",)) is True


def test_a_branch_may_still_drive_its_own_lifecycle_row() -> None:
    """The self-write exemption is a reviewed policy, not a violation."""

    assert set(SELF_WRITABLE_MAIN_ONLY_TABLES) <= set(MAIN_ONLY_PROJECT_TABLES)
    with selected_branch_scope(uuid.uuid4()):
        assert branch_illegal_writes(SELF_WRITABLE_MAIN_ONLY_TABLES) == []
