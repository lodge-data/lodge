"""Every kind a branch can fork must be a kind a branch can rebase.

The drift this ratchets against is not cosmetic. A ``resource_kind`` that
reaches ``ensure_working_copy`` but is missing from ``NAMED_MODELS`` produces a
committed branch change that ``divergence_conflicts`` reports as
``main_diverged`` / "unsupported copy-on-write resource kind" and that
``rebase`` refuses with the same string -- a merge blocker with no resolution
from inside the branch, whose only escape is abandoning the work.

That is not hypothetical: the hand-written list drifted fourteen kinds behind
the code that forks them, and it took an operator stuck on a branch to find it.
The list is now derived from the asset registry; this test is what keeps a
non-registry kind (a module-level ``*_RESOURCE_KIND`` constant, say) from
reintroducing the gap.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

import backend.models.registry  # noqa: F401 -- resolve model FKs before the registry loads
from backend.modules.project_branches.branch_checks import NAMED_MODELS

pytestmark = pytest.mark.unit

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
_FORKING_CALLS = {"ensure_working_copy", "record_working_copy_change"}

# Call sites whose ``resource_kind`` cannot be resolved statically. Only one is
# allowed: ``lifecycle`` forks with ``kind.value`` for ANY registered asset
# kind, which is precisely why the map is derived from the registry rather than
# listed. Anything else unresolvable is a hole in this scan, not a pass.
_UNRESOLVABLE_ALLOWED = {"backend/modules/assets/lifecycle.py"}


def _literal_resource_kinds() -> dict[str, set[str]]:
    """Every literal ``resource_kind`` passed to a forking call, by kind."""

    found: dict[str, set[str]] = {}
    for path in sorted((_REPO_ROOT / "backend").rglob("*.py")):
        if "tests" in path.parts or "migrations" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text())
        except SyntaxError:  # pragma: no cover - not our source
            continue
        relative = str(path.relative_to(_REPO_ROOT))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
            if name not in _FORKING_CALLS:
                continue
            for keyword in node.keywords:
                if keyword.arg != "resource_kind":
                    continue
                value = keyword.value
                site = f"{relative}:{node.lineno}"
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    found.setdefault(value.value, set()).add(site)
                elif isinstance(value, ast.Name):
                    # A module-level constant, e.g. ``REPORT_RESOURCE_KIND``.
                    # Resolved rather than skipped: two real kinds are passed
                    # this way, and silently dropping them is exactly the blind
                    # spot that let the map drift in the first place.
                    literal = _module_constant(tree, value.id)
                    found.setdefault(literal or f"<unresolved:{relative}>", set()).add(site)
                elif isinstance(value, ast.Attribute):
                    rendered = ast.unparse(value)
                    if rendered.startswith("AssetKind."):
                        kind_name = rendered.removeprefix("AssetKind.").removesuffix(".value")
                        found.setdefault(f"<AssetKind:{kind_name}>", set()).add(site)
                    else:
                        found.setdefault(f"<unresolved:{relative}>", set()).add(site)
                else:
                    found.setdefault(f"<unresolved:{relative}>", set()).add(site)
    return found


def _module_constant(tree: ast.Module, name: str) -> str | None:
    """The string a module-level ``NAME = "literal"`` assignment binds."""

    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
        else:
            continue
        if name in targets and isinstance(node.value, ast.Constant):
            if isinstance(node.value.value, str):
                return node.value.value
    return None


def test_every_forked_resource_kind_can_be_rebased() -> None:
    from backend.modules.assets import AssetKind

    resolved: dict[str, set[str]] = {}
    for raw, sites in _literal_resource_kinds().items():
        if raw.startswith("<AssetKind:"):
            member = raw.removeprefix("<AssetKind:").removesuffix(">")
            resolved.setdefault(getattr(AssetKind, member).value, set()).update(sites)
        else:
            resolved.setdefault(raw, set()).update(sites)

    unresolvable = {
        kind: sorted(sites)
        for kind, sites in resolved.items()
        if kind.startswith("<unresolved:")
        and not any(allowed in site for site in sites for allowed in _UNRESOLVABLE_ALLOWED)
    }
    assert not unresolvable, (
        "These fork sites pass a resource_kind this scan cannot resolve, so the "
        "registration ratchet cannot see them. Pass a literal or a module-level "
        "string constant:\n"
        + "\n".join(f"  {kind}: {sites}" for kind, sites in sorted(unresolvable.items()))
    )

    missing = {
        kind: sorted(sites)
        for kind, sites in resolved.items()
        if not kind.startswith("<unresolved:") and kind not in NAMED_MODELS
    }

    assert not missing, (
        "These resource kinds are forked into branch working copies but are not "
        "registered in NAMED_MODELS, so any branch that edits one is left with a "
        "main_diverged conflict that rebase refuses and nothing can resolve:\n"
        + "\n".join(f"  {kind}: {sites}" for kind, sites in sorted(missing.items()))
    )


def test_named_models_only_registers_branch_scoped_models() -> None:
    """A kind with no ``project_branch_id`` cannot be forked.

    Registering one would claim rebase support the fork path cannot provide,
    and the failure would surface as a confusing empty result rather than the
    honest "this kind is not forkable".
    """

    unforkable = sorted(
        kind
        for kind, (model, _name) in NAMED_MODELS.items()
        if not hasattr(model, "project_branch_id")
    )
    assert not unforkable, (
        f"NAMED_MODELS registers kinds whose model has no project_branch_id: {unforkable}"
    )


def test_named_models_name_columns_exist_on_their_models() -> None:
    """The name column is read off the row during the name-uniqueness check.

    A wrong column name is an AttributeError at merge-review time -- on the
    surface an operator opens precisely when a merge is already in trouble.
    """

    broken = sorted(
        f"{kind}.{name}" for kind, (model, name) in NAMED_MODELS.items() if not hasattr(model, name)
    )
    assert not broken, f"NAMED_MODELS names columns that do not exist: {broken}"
