"""Ontology payloads have one canonical renderer and no unchecked field serializer.

RLS selects readable records and protected values. The renderer rejoins readable
values and applies operation refusals, so callers may emit its result directly.
The public-field builders are deliberately lower level: each use must flow into
admission, including the two API builders that assemble their payload first.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

pytestmark = pytest.mark.contract
_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
_BACKEND = _REPO_ROOT / "backend"
_SKIP_DIRS = {"tests", "migrations", "__pycache__", ".venv", "node_modules"}
_RENDERER = "backend.modules.ontology.record_rendering"
_RENDERERS = {"render_entity", "render_entities", "render_relationship", "render_relationships"}
_FIELDS = {"entity_fields", "relationship_fields"}
_BOUNDARY = _RENDERERS | _FIELDS | {"admit_rendered"}


def _production_python_files() -> list[pathlib.Path]:
    return [
        path
        for path in _BACKEND.rglob("*.py")
        if not (_SKIP_DIRS & set(path.relative_to(_REPO_ROOT).parts))
    ]


def _name(call: ast.Call) -> str | None:
    return call.func.id if isinstance(call.func, ast.Name) else None


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def _function(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> ast.AST | None:
    while node in parents:
        node = parents[node]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node
    return None


def _imports(tree: ast.AST) -> dict[str, str]:
    return {
        alias.asname or alias.name: alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == _RENDERER
        for alias in node.names
    }


def _boundary_violations(tree: ast.AST, relative: str) -> list[int]:
    imports = _imports(tree)
    parents = _parents(tree)
    local_renderer = relative == "backend/modules/ontology/record_rendering.py"
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if any(alias.name in _BOUNDARY for alias in node.names) and node.module != _RENDERER:
                bad.append(node.lineno)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in (_BOUNDARY | set(imports)) and not local_renderer:
                bad.append(node.lineno)
        elif isinstance(node, ast.Call):
            if _name(node) in (_BOUNDARY | set(imports)) and not local_renderer:
                scope = _function(node, parents)
                lexical = {
                    alias.asname or alias.name
                    for statement in ast.walk(tree)
                    if isinstance(statement, ast.ImportFrom)
                    and statement.module == _RENDERER
                    and _function(statement, parents) in (None, scope)
                    for alias in statement.names
                }
                if _name(node) not in lexical:
                    bad.append(node.lineno)
            elif isinstance(node.func, ast.Attribute) and node.func.attr in _BOUNDARY:
                bad.append(node.lineno)
        elif isinstance(node, ast.arg) and node.arg in imports:
            bad.append(node.lineno)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id in imports for target in targets):
                bad.append(node.lineno)
    return bad


def _summary_rows_without_properties(
    call: ast.Call,
    function: ast.AST | None,
    parents: dict[ast.AST, ast.AST],
    relative: str,
) -> bool:
    """The one builder whose rows are loaded without the properties column.

    It must stay inside the summary branch and read the summary loader's rows;
    a full row there would carry unadmitted values.
    """
    if relative != "backend/modules/ontology/read_models/entity_windows.py" or function is None:
        return False
    loads = [
        ast.unparse(node.value)
        for node in ast.walk(function)
        if isinstance(node, ast.Assign)
        and any(ast.unparse(target) == "self._relationships" for target in node.targets)
    ]
    if len(loads) != 1 or not loads[0].startswith("relationship_summaries_by_id("):
        return False
    if " if view == 'summary' else " not in loads[0]:
        return False
    node: ast.AST = call
    while node in parents:
        parent = parents[node]
        if isinstance(parent, ast.If) and ast.unparse(parent.test) == "view == 'summary'":
            return node in parent.body
        node = parent
    return False


def _field_bypasses(tree: ast.AST, relative: str) -> list[int]:
    parents = _parents(tree)
    imports = _imports(tree)
    bad = []
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or imports.get(_name(call)) not in _FIELDS:
            continue
        ancestor = parents.get(call)
        while ancestor is not None and not isinstance(
            ancestor, (ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            if isinstance(ancestor, ast.Call) and imports.get(_name(ancestor)) == "admit_rendered":
                break
            ancestor = parents.get(ancestor)
        else:
            ancestor = None
        if isinstance(ancestor, ast.Call):
            continue
        function = _function(call, parents)
        if _summary_rows_without_properties(call, function, parents, relative):
            continue
        site = f"{relative}::{getattr(function, 'name', '')}"
        allowed = {
            "backend/api/ontology/entities.py::get_entity": "result",
            "backend/api/ontology/entity_hydration.py::hydrate_entity_rows": "rows",
        }
        row_name = allowed.get(site)
        assignment = parents.get(call)
        while assignment is not None and not isinstance(assignment, (ast.Assign, ast.Return)):
            assignment = parents.get(assignment)
        expected = "result" if row_name == "result" else "rendered_entities"
        assigned = isinstance(assignment, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == expected for target in assignment.targets
        )
        admissions = (
            [
                node
                for node in ast.walk(function)
                if isinstance(node, ast.Call)
                and imports.get(_name(node)) == "admit_rendered"
                and len(node.args) > 3
                and ast.unparse(node.args[3]) == ("[result]" if row_name == "result" else "rows")
                and node.lineno > call.lineno
            ]
            if function is not None
            else []
        )
        returns = (
            [
                node.lineno
                for node in ast.walk(function)
                if isinstance(node, ast.Return) and node.lineno > call.lineno
            ]
            if function is not None
            else []
        )
        if (
            row_name is None
            or not assigned
            or len(admissions) != 1
            or not returns
            or admissions[0].lineno >= min(returns)
        ):
            bad.append(call.lineno)
        elif row_name == "rows":
            # Only the identity-only summary branch may skip property admission.
            guards = [
                node
                for node in ast.walk(function)
                if isinstance(node, ast.If)
                and ast.unparse(node.test) == "view != 'summary'"
                and admissions[0] in list(ast.walk(node))
            ]
            if not guards or not any(
                k.arg == "operation" and ast.unparse(k.value) == "operation"
                for k in admissions[0].keywords
            ):
                bad.append(call.lineno)
    return bad


def test_canonical_renderer_imports_cannot_be_shadowed_or_replaced():
    sites = []
    bad = []
    for path in _production_python_files():
        relative = str(path.relative_to(_REPO_ROOT))
        tree = ast.parse(path.read_text())
        sites.extend(
            (relative, node.lineno)
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and any(alias.name in _BOUNDARY for alias in node.names)
        )
        bad.extend((relative, line) for line in _boundary_violations(tree, relative))
    assert len(sites) >= 25, "renderer import population unexpectedly disappeared"
    assert not bad, bad


def test_every_low_level_field_builder_reaches_admission_at_its_own_site():
    bad = []
    for path in _production_python_files():
        relative = str(path.relative_to(_REPO_ROOT))
        tree = ast.parse(path.read_text())
        # Renderer-local calls use locally defined boundary names.
        if relative == "backend/modules/ontology/record_rendering.py":
            tree.body.insert(
                0,
                ast.ImportFrom(
                    module=_RENDERER, names=[ast.alias(name=name) for name in _BOUNDARY], level=0
                ),
            )
        bad.extend(f"{relative}:{line}" for line in _field_bypasses(tree, relative))
    assert not bad, bad


def test_summary_branch_does_not_emit_properties_or_generated_text():
    tree = ast.parse((_BACKEND / "api/ontology/entity_hydration.py").read_text())
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "entity_summary_row"
    )
    payload = next(node.value for node in ast.walk(function) if isinstance(node, ast.Return))
    assert isinstance(payload, ast.Dict)
    assert {key.value for key in payload.keys} == {
        "id",
        "entity_type",
        "canonical_name",
        "mention_count",
    }


@pytest.mark.parametrize(
    ("body", "bad"),
    [
        ("return admit_rendered(s, k, p, [entity_fields(e)])", False),
        ("return entity_fields(e)", True),
        ("safe = admit_rendered(s,k,p,[entity_fields(e)])\n    return entity_fields(other)", True),
    ],
)
def test_one_admitted_site_cannot_cover_a_raw_sibling(body, bad):
    tree = ast.parse(
        f"from {_RENDERER} import admit_rendered, entity_fields\n"
        f"def payload(s,k,p,e,other):\n    {body}\n"
    )
    assert bool(_field_bypasses(tree, "new.py")) is bad


@pytest.mark.parametrize(
    "source",
    [
        "from elsewhere import render_entity\nrender_entity(s,e)",
        f"from {_RENDERER} import render_entity\ndef render_entity(s,e): return e.properties",
        f"from {_RENDERER} import render_entity\nrender_entity = lambda s,e: e.properties",
        "def payload(render_entity,s,e): return render_entity(s,e)",
        f"from {_RENDERER} import render_entity\n"
        "def payload(render_entity,s,e): return render_entity(s,e)",
        f"def safe():\n    from {_RENDERER} import render_entity\n"
        "def elsewhere(s,e): return render_entity(s,e)",
    ],
)
def test_renderer_name_or_neighbour_import_cannot_bless_another_implementation(source):
    assert _boundary_violations(ast.parse(source), "new.py")
