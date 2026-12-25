"""No code path hard-deletes an entity row without writing its tombstone (G1).

An entity id that Lodge issued must keep answering: as the entity, as its
survivor, or as a tombstone that says why it ended. The tombstone is written
by ``tombstone_entities`` in the same transaction, immediately before the
delete. This scan finds every place the backend can remove rows from
``entities`` and requires each one to either call ``tombstone_entities`` in the
same function or appear in ``NOT_ENTITY_DELETES`` with the reason it cannot
reach an entity row. A new delete site fails this test until it does one of
the two, so the choice is always made by a person.

What the scan recognises, in non-test backend code outside migrations:

* SQL text that deletes from ``entities`` or from a name chosen at run time;
* ``delete(Entity)`` and any ``delete(...)`` of a model or table held in a
  variable, including ``sa.delete`` and ``sa_delete``;
* ``session.delete(entity)`` of a variable named for an entity.

The database also deletes entity rows by cascade when a project or tenant row
is deleted. Those removals take the project's tombstones with them
(``entity_tombstones.project_id`` cascades), because nothing is left to resolve
ids against.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

BACKEND = Path(__file__).resolve().parents[3]
ROOT = BACKEND.parent
_DELETE_SQL = re.compile(r"\bDELETE\s+FROM\s+(?:public\.)?(?:entities\b|\{)", re.IGNORECASE)
_DELETE_CALLS = {"delete", "sa_delete"}
_WRITER = "tombstone_entities"

#: Files with a delete the scan recognises that cannot reach an entity row.
NOT_ENTITY_DELETES: dict[str, str] = {
    "backend/modules/video_storyboards/store.py": (
        "finish_generation deletes only superseded VideoStoryboard rows for the same file"
    ),
    "backend/core/ontology/purge/statements.py": (
        "delete_ids refuses the Entity model; purges archive entity rows"
    ),
    "backend/core/ops/tasks/retention/purge.py": (
        "deletes aged search and embed telemetry rows (four named models), none of which is Entity"
    ),
    "backend/core/vectors/pgvector.py": "deletes vector-store rows by vector id, not entities",
    "backend/modules/compliance/user_erasure.py": (
        "erases the rows of the user-owned models in the erase manifest, none of which is Entity"
    ),
    "backend/modules/ontology/e2e_scale/project_cleanup.py": (
        "removes a throwaway harness project and everything in it; its tombstones cascade with "
        "the project row, so there is no project left to resolve ids in"
    ),
    "backend/modules/ontology/identity_resolution/runs/reset.py": (
        "table name is checked against three resolution tables (candidates, decisions, "
        "checkpoints) before the statement is built"
    ),
    "backend/modules/ontology/tabular_mapping/materialization/run_scratch.py": (
        "deletes a materialization run's scratch rows"
    ),
    "backend/modules/ontology/tabular_mapping/materialization/scratch_reclamation.py": (
        "reclaims run scratch tables"
    ),
    "backend/modules/permissions/data_access/resolution_claim_review.py": (
        "applies only the namespace and claim kinds, so the table is identity_namespaces or "
        "entity_identifier_claims"
    ),
    "backend/modules/project_branches/merge_annotations.py": (
        "deletes Main annotation rows (ANNOTATION_TABLES) a branch's annotation replaces"
    ),
    "backend/modules/project_branches/merge_layered_foreign.py": (
        "deletes Main twins of branch facts in foreign-target tables, never entities"
    ),
    "backend/modules/project_branches/merge_layered_main_rows.py": (
        "deletes Main twins in fact tables (columns that reference entities), not the entities"
    ),
    "backend/modules/project_branches/merge_layered_references.py": (
        "deletes duplicate network_workspace_entities and revision-membership rows"
    ),
    "backend/modules/project_branches/merge_layered_restore.py": (
        "deletes the foreign-target registry rows and the residual branch row"
    ),
    "backend/modules/project_branches/merge_layered_timeseries.py": (
        "deletes superseded time-series publication rows"
    ),
    "backend/scripts/repairs/repair_merged_working_copy_facts.py": (
        "deletes Main twins in fact tables (columns that reference entities), not the entities"
    ),
}


def _text(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value if isinstance(part, ast.Constant) else "{}" for part in node.values
        )
    return None


def _is_model_class(node: ast.AST) -> bool:
    name = node.id if isinstance(node, ast.Name) else getattr(node, "attr", "")
    return isinstance(node, (ast.Name, ast.Attribute)) and name[:1].isupper() and name != "Entity"


def _delete_site(node: ast.AST) -> bool:
    text = _text(node)
    if text is not None and _DELETE_SQL.search(text):
        return True
    if not isinstance(node, ast.Call):
        return False
    function = node.func
    if isinstance(function, ast.Name) and function.id in _DELETE_CALLS and node.args:
        return not _is_model_class(node.args[0])
    if (
        isinstance(function, ast.Attribute)
        and function.attr == "delete"
        and isinstance(function.value, ast.Name)
    ):
        if function.value.id in {"sa", "sqlalchemy"} and node.args:
            return not _is_model_class(node.args[0])
        return (
            len(node.args) == 1
            and isinstance(node.args[0], ast.Name)
            and "entit" in node.args[0].id.lower()
        )
    return False


def _calls_writer(function: ast.AST) -> bool:
    return any(
        isinstance(node, ast.Call)
        and (
            getattr(node.func, "id", None) == _WRITER or getattr(node.func, "attr", None) == _WRITER
        )
        for node in ast.walk(function)
    )


def _scan() -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    """Delete sites by file: those with the writer in the same function, and those without."""

    covered: dict[str, list[int]] = {}
    uncovered: dict[str, list[int]] = {}
    for path in sorted(BACKEND.rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        if "/tests/" in relative or "/migrations/" in relative:
            continue
        tree = ast.parse(path.read_text(), filename=relative)
        functions = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        for function in functions:
            inner = {
                id(child)
                for nested in ast.walk(function)
                if nested is not function
                and isinstance(nested, (ast.FunctionDef, ast.AsyncFunctionDef))
                for child in ast.walk(nested)
            }
            sites = [
                node.lineno
                for node in ast.walk(function)
                if id(node) not in inner and _delete_site(node)
            ]
            if sites:
                target = covered if _calls_writer(function) else uncovered
                target.setdefault(relative, []).extend(sites)
        in_function = {id(node) for function in functions for node in ast.walk(function)}
        module_sites = [
            node.lineno
            for node in ast.walk(tree)
            if id(node) not in in_function and _delete_site(node)
        ]
        if module_sites:
            uncovered.setdefault(relative, []).extend(module_sites)
    return covered, uncovered


def test_every_entity_delete_writes_a_tombstone_or_is_accounted_for() -> None:
    _, uncovered = _scan()
    unaccounted = {
        path: lines for path, lines in uncovered.items() if path not in NOT_ENTITY_DELETES
    }
    assert not unaccounted, (
        "These functions delete rows without writing an entity tombstone. If the delete can reach "
        "the entities table, call backend.modules.ontology.entity_tombstones.tombstone_entities "
        "with the ids and a reason immediately before it. If it cannot, add the file to "
        "NOT_ENTITY_DELETES with the reason: "
        + "; ".join(f"{path}:{lines}" for path, lines in sorted(unaccounted.items()))
    )


def test_the_allowlist_has_no_stale_entries() -> None:
    covered, uncovered = _scan()
    stale = sorted(path for path in NOT_ENTITY_DELETES if path not in uncovered)
    assert not stale, (
        "NOT_ENTITY_DELETES lists files with no recognised delete, or that now call the "
        f"tombstone writer; remove them: {stale}"
    )
    assert all(NOT_ENTITY_DELETES.values())
    assert not set(NOT_ENTITY_DELETES) & set(covered)


def test_the_known_entity_delete_paths_are_covered_by_the_writer() -> None:
    covered, _ = _scan()
    assert {
        "backend/modules/project_branches/merge_layered_flip.py",
        "backend/modules/project_branches/discard.py",
        "backend/modules/project_branches/purge.py",
    } <= set(covered)
