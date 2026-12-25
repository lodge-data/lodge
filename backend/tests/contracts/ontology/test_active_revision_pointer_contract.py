"""Architecture contract for active entity graph revision access."""

from __future__ import annotations

from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[4]
_PRODUCTION_ROOTS = (
    _REPO_ROOT / "backend" / "api",
    _REPO_ROOT / "backend" / "core",
    _REPO_ROOT / "backend" / "modules",
    _REPO_ROOT / "backend" / "scripts",
)
_ALLOWED_RAW_POINTER_FILES = {
    Path("backend/modules/ontology/active_revision_access.py"),
    # The merge flip moves Main's pointer to a fast-forwarded branch head.
    Path("backend/modules/project_branches/merge_graph_revisions.py"),
}
_RAW_POINTER_PATTERNS = (
    "project.active_entity_graph_revision_id",
    "Project.active_entity_graph_revision_id",
    "branch.active_entity_graph_revision_id",
    "ProjectBranch.active_entity_graph_revision_id",
    "SELECT active_entity_graph_revision_id",
    "SET active_entity_graph_revision_id",
)


def test_active_entity_graph_revision_reads_go_through_revision_helpers() -> None:
    """Pointer reads and writes go through the scope-aware revision helpers.

    Main and each branch have their own pointer. Code that reads or writes
    ``projects.active_entity_graph_revision_id`` directly reads Main's head
    inside a branch, or lets branch resolution move Main's pointer to a
    revision Main cannot see.
    """

    violations: list[str] = []
    for root in _PRODUCTION_ROOTS:
        for path in root.rglob("*.py"):
            relative_path = path.relative_to(_REPO_ROOT)
            if relative_path in _ALLOWED_RAW_POINTER_FILES:
                continue
            for line_number, line in enumerate(path.read_text().splitlines(), start=1):
                if any(pattern in line for pattern in _RAW_POINTER_PATTERNS):
                    violations.append(f"{relative_path}:{line_number}: {line.strip()}")

    assert violations == []
