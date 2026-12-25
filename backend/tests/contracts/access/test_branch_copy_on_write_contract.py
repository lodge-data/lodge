"""Mutating an inherited Main row from a branch must fork the row first.

Branch isolation is enforced at flush: ``_enforce_project_branch_write_scope``
raises when code running inside a project branch mutates a row Main owns.
Copy-on-write is the escape -- ``ensure_working_copy`` hands back a
branch-owned copy, links it to the Main row it came from, and merge promotes
that copy back. Copy-on-write is opt-in, so for a long time only a handful of
call sites took it, and every other write path did its whole job inside a
branch and then died at flush. The operator saw "requires an
ensure_working_copy capability that is not exposed" for work as ordinary as
retiring a mapping or renaming a workspace.

This contract stops that set from growing again. It walks every mutation of a
forkable resource and compares it against a frozen inventory of the paths that
still do not fork. Fixing a path means deleting its line here; nothing may be
added without a reviewer deciding, in the diff, that an operator hitting that
path inside a branch is acceptable.

What it covers: in-place attribute mutation of a row read back from a model
whose working copy merge knows how to promote.

What it deliberately does not cover:

- Deletes. A branch-safe delete is a tombstone (``record_branch_deletion``) or
  a branch-conditional ``session.delete``, and both idioms are unrecognizable
  from the shape of the call. Scanning them produced false entries on paths
  that were already correct, which is how an inventory stops being read.
- Ordering. The fork is looked for anywhere in the function, so mutating a row
  and forking it afterwards reads as guarded. Proving the order needs flow
  analysis; the write guard still catches that case at runtime.
- Rows created inside the branch. A new row is stamped with the branch already,
  so there is nothing to copy, and constructor results are excluded.
- Tables with no ``project_branch_id`` at all. Those are Main-only or
  branch-control state and are governed by ``project_branch_contract`` and the
  preflight contract beside this one.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from backend.core.project_branches.contract import CONVERSATION_PLANE_TABLES
from backend.models.registry import register_models
from backend.modules.assets import model_for
from backend.modules.assets.registry import all_kinds
from backend.modules.project_branches.merge_resources import _SCOPED_MODELS

pytestmark = pytest.mark.contract

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]

#: Trees excluded from the scan. Model definitions declare columns rather than
#: write them, and ``project_branches`` is the branch machinery itself: merge,
#: rebase and purge write Main deliberately, under an exemption.
_UNSCANNED_TREES = (
    "backend/models/",
    "backend/modules/project_branches/",
)

#: Every way a caller can be handed a row it is allowed to mutate inside a
#: branch. Each is verified below to actually fork -- a name added here without
#: the fork underneath it fails, so this cannot be used to silence a finding.
COPY_ON_WRITE_ENTRY_POINTS: dict[str, str] = {
    "ensure_working_copy": "the generic fork, for any model merge can promote",
    "ensure_branch_entity": "entity fork that also forks adjacent relationships",
    "ensure_branch_relationship": "relationship fork",
    "require_branch_owned_table": (
        "DataTable fork; the physical Postgres relation is copied instead of the "
        "row, because pg_table_name is globally allocated"
    ),
    "create_branch_snapshot": "atomic physical DataTable snapshot and logical branch change",
    "_branch_owned_workspace": "document workspace fork, taken once per agent write action",
    "_ensure_branch_owned": "entity-type and relationship-type fork",
    "_get_or_create_workspace": "network workspace fork before an agent task updates it",
    "writable_connector": "connector fork before a sync writes its state back",
    "writable_document": "document fork before ingestion rewrites its blob",
}

#: Mutations of a forkable resource that still do not take a working copy.
#:
#: Two kinds of entry live here and the difference is not visible to the
#: scanner: paths that never run with a branch checked out (ops recovery jobs,
#: seed scripts, corpus sync, which run on Main), and paths that simply have not
#: been forked yet and will refuse an operator inside a branch.
#:
#: The set may only shrink. Fork the row -- or make the path refuse in a way an
#: operator can act on, the way ``restore_datatable_metadata`` does -- and then
#: delete the entry. Equality is asserted, so a fixed path that stays listed
#: fails just as loudly as a new one that appears.
UNFORKED_BRANCH_MUTATIONS: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("backend/api/documents/chunks.py", "create_chunk", "Document"),
        (
            "backend/api/realtime_materialization/document.py",
            "_apply_document_writeback",
            "DocumentWorkspace",
        ),
        (
            "backend/api/realtime_materialization/spreadsheet.py",
            "_apply_spreadsheet_writeback",
            "SpreadsheetWorkspace",
        ),
        (
            "backend/api/realtime_materialization/transform.py",
            "_apply_transform_writeback",
            "Transform",
        ),
        (
            "backend/core/ontology/provenance/contributions.py",
            "_cleanup_legacy_document_contributions",
            "Entity",
        ),
        ("backend/core/ops/project_artifact_recovery.py", "attach_table", "DataTable"),
        (
            "backend/core/ops/project_artifact_recovery_native.py",
            "attach_native_table",
            "DataTable",
        ),
        (
            "backend/modules/asset_graph/assets/document_chunks.py",
            "materialize_document_chunks",
            "Document",
        ),
        (
            "backend/modules/asset_graph/assets/document_vectors.py",
            "materialize_document_vectors",
            "Document",
        ),
        (
            "backend/modules/asset_graph/assets/tabular_agent_entities_cleanup.py",
            "cleanup_stale_row_agent_contributions",
            "Entity",
        ),
        (
            "backend/modules/ontology/graph_facts/writes.py",
            "_touch_relationship_endpoints",
            "Entity",
        ),
        # Operation runs are created in their execution branch, then resumed by
        # stable run id. Forking would break the execution receipt; both worker
        # paths reject a branch mismatch before mutating the run.
        (
            "backend/modules/ontology/operations/connector_write.py",
            "execute",
            "OntologyOperationRun",
        ),
        (
            "backend/modules/ontology/operations/execution_worker.py",
            "execute_claimed_operation",
            "OntologyOperationRun",
        ),
        (
            "backend/modules/ontology/vocabulary_resolution/alias_learning.py",
            "learn_alias_for_bind",
            "RelationshipTypeDefinition",
        ),
        ("backend/modules/versions/restore/__init__.py", "restore_datatable_metadata", "DataTable"),
        (
            "backend/modules/web_corpus/table_asset_materializer.py",
            "_repair_existing_mapping_document_link",
            "DataTable",
        ),
        ("backend/scripts/seeds/seed_search_benchmark.py", "ensure_entities", "Entity"),
        ("backend/scripts/seeds/seed_search_benchmark.py", "ensure_transform", "Transform"),
    }
)

#: Same inventory, for code the public source tree leaves out.
UNFORKED_PRIVATE_MUTATIONS: frozenset[tuple[str, str, str]] = frozenset(
    {
        (
            "backend/modules/ontology/recovery/core_relationship_projection.py",
            "_relationship_type",
            "RelationshipTypeDefinition",
        ),
    }
)


def _forkable_models() -> dict[str, str]:
    """Model class names whose working copy merge knows how to promote.

    Derived from the two maps promotion itself dispatches on, so a table that
    becomes forkable is scanned from the commit that makes it promotable, and a
    branch-capable table merge cannot promote is not held to a rule it has no
    way to satisfy. The conversation plane is excluded: it carries
    ``project_branch_id`` to record the scope a turn ran in, and is owned by
    nobody's branch.
    """

    register_models()
    models = {model.__name__: model.__tablename__ for model in _SCOPED_MODELS.values()}
    for entry in all_kinds():
        model = model_for(entry.kind.value)
        if hasattr(model, "project_branch_id"):
            models[model.__name__] = model.__tablename__
    return {name: table for name, table in models.items() if table not in CONVERSATION_PLANE_TABLES}


def _called_names(node: ast.AST) -> set[str]:
    """Every callee name in a subtree, whether called plainly or as a method."""

    names: set[str] = set()
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        if isinstance(child.func, ast.Name):
            names.add(child.func.id)
        elif isinstance(child.func, ast.Attribute):
            names.add(child.func.attr)
    return names


def _bindings(node: ast.AST) -> tuple[list[ast.expr], ast.expr] | None:
    if isinstance(node, ast.Assign):
        return node.targets, node.value
    if isinstance(node, ast.AnnAssign) and node.value is not None:
        return [node.target], node.value
    if isinstance(node, ast.For):
        return [node.target], node.iter
    return None


def _assignment_targets(node: ast.AST) -> list[ast.expr]:
    if isinstance(node, ast.Assign):
        return node.targets
    if isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        return [node.target]
    return []


def _unforked_mutations_in(
    tree: ast.AST,
    relative_path: str,
    forkable: set[str],
) -> set[tuple[str, str, str]]:
    found: set[tuple[str, str, str]] = set()
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        rows: dict[str, str] = {}
        forked: set[str] = set()
        for node in ast.walk(function):
            binding = _bindings(node)
            if binding is None:
                continue
            targets, value = binding
            mentioned = {n.id for n in ast.walk(value) if isinstance(n, ast.Name)} & forkable
            called = _called_names(value)
            for target in targets:
                if not isinstance(target, ast.Name):
                    continue
                if called & set(COPY_ON_WRITE_ENTRY_POINTS):
                    forked.add(target.id)
                for model in mentioned - called:
                    # ``model in called`` means the row was constructed here, so
                    # it is branch-owned already and has nothing to copy.
                    rows[target.id] = model
        for node in ast.walk(function):
            for target in _assignment_targets(node):
                if not isinstance(target, ast.Attribute):
                    continue
                if not isinstance(target.value, ast.Name):
                    continue
                name = target.value.id
                if name in rows and name not in forked:
                    found.add((relative_path, function.name, rows[name]))
    return found


def _scanned_sources() -> list[tuple[str, ast.AST]]:
    sources: list[tuple[str, ast.AST]] = []
    for path in sorted((_REPO_ROOT / "backend").rglob("*.py")):
        if "tests" in path.parts or "migrations" in path.parts:
            continue
        relative_path = str(path.relative_to(_REPO_ROOT))
        if relative_path.startswith(_UNSCANNED_TREES):
            continue
        try:
            sources.append((relative_path, ast.parse(path.read_text())))
        except SyntaxError:  # pragma: no cover - not our source
            continue
    return sources


def test_branch_mutations_fork_the_row_or_stay_on_a_shrinking_inventory() -> None:
    forkable = set(_forkable_models())
    found: set[tuple[str, str, str]] = set()
    for relative_path, tree in _scanned_sources():
        found |= _unforked_mutations_in(tree, relative_path, forkable)

    expected = UNFORKED_BRANCH_MUTATIONS | {
        entry for entry in UNFORKED_PRIVATE_MUTATIONS if (_REPO_ROOT / entry[0]).exists()
    }
    unreviewed = sorted(found - expected)
    stale = sorted(expected - found)
    assert found == expected, (
        "A branch-capable resource is mutated without taking a working copy. "
        "Inside a checked-out branch this does the whole job and then dies at "
        "flush, and the operator is told a capability is missing. Fork the row "
        "with ensure_working_copy before writing it. "
        f"Unreviewed: {unreviewed}; already fixed, delete the entry: {stale}"
    )


def test_every_copy_on_write_entry_point_actually_forks_the_row() -> None:
    """The list of entry points is verified, not trusted.

    A fork is a new branch-owned row plus the change that links it back to the
    Main row it came from. Every name the scan accepts as a fork has to do both,
    or the scan is being told to ignore a write that never became branch-owned.
    """

    forking: set[str] = set()
    for path in sorted((_REPO_ROOT / "backend").rglob("*.py")):
        if "tests" in path.parts or "migrations" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text())
        except SyntaxError:  # pragma: no cover - not our source
            continue
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if function.name not in COPY_ON_WRITE_ENTRY_POINTS:
                continue
            if _called_names(function) & {
                "ensure_working_copy",
                "record_branch_change",
                "create_branch_snapshot",
            }:
                forking.add(function.name)

    assert forking == set(COPY_ON_WRITE_ENTRY_POINTS), (
        "A name listed as a copy-on-write entry point never forks the row, so "
        "every mutation it appears to guard is still a Main write. "
        f"Not a fork: {sorted(set(COPY_ON_WRITE_ENTRY_POINTS) - forking)}"
    )
