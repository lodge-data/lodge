"""A capability's grade says who holds it; ``mutates`` says whether it changes state.

The two agree for almost every catalog entry, and that near-agreement is the
hazard. Four policy boundaries pick a write export-control operation over a read
one, and each used to ask ``CAPABILITY_SPECS[cap].grade != "read"``. That reads
as correct until the first capability where the two questions have different
answers -- and then a mutation is evaluated against a read-grade policy, quietly
and with every other contract green.

``asset.comment.write`` is that first capability: read grade, because
``storage_project_role`` collapses member/viewer/editor to the stored role
"viewer" and every project member has always been able to comment, but it
plainly mutates. So the boundaries now ask :func:`capability_mutates`, and this
file pins the two properties that keeps honest:

1. the divergent set is an explicit allowlist, so a second one is a decision
   somebody made rather than a default nobody noticed, and
2. no policy boundary goes back to comparing the grade at the call site.
"""

from __future__ import annotations

import ast
import pathlib

from backend.core.authz.capabilities import (
    CAPABILITY_CATALOG,
    KNOWN_CAPABILITIES,
    capability_mutates,
)

# Read grade means every project member holds it. A capability here is one that
# a plain member may exercise AND that changes state. Adding a name is a real
# decision: it means "any member may change this", so it needs the same scrutiny
# as widening a gate. Removing one is always safe.
READ_GRADE_BUT_MUTATING = frozenset({"asset.comment.write"})

# Where a policy boundary chooses a write operation over a read one. These must
# ask capability_mutates(), never the grade.
POLICY_BOUNDARY_MODULES = (
    "backend/api/network/site_model_access.py",
    "backend/api/document_workspaces/helpers.py",
    "backend/api/realtime/access.py",
    # The Ontology Studio control tool became the fourth boundary when its
    # read-vs-write policy branch stopped keying off a role string. It was added
    # to the codebase in the same change that wrote this contract and was left
    # out of this list -- so the guard covered three quarters of its subject
    # while reading as complete, which is the shape it exists to prevent.
    "backend/core/agent/ontology_workspace/control_tool.py",
)

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]


def test_the_divergent_set_is_exactly_the_allowlist() -> None:
    """Grade and mutation may disagree only where the catalog says so out loud."""
    divergent = {
        str(spec.name)
        for spec in CAPABILITY_CATALOG
        if capability_mutates(str(spec.name)) != (spec.grade != "read")
    }
    assert divergent == READ_GRADE_BUT_MUTATING, (
        "The set of capabilities whose grade and mutation answers disagree has "
        f"changed. Expected {sorted(READ_GRADE_BUT_MUTATING)}, found "
        f"{sorted(divergent)}. If you added one, add it here deliberately: a "
        "read-grade mutating capability means every project member may change "
        "something, and four policy boundaries key their write/read operation "
        "off this."
    )


def test_every_allowlisted_name_is_real_and_actually_read_grade() -> None:
    """A stale allowlist entry would make the ratchet stop biting."""
    grades = {str(spec.name): spec.grade for spec in CAPABILITY_CATALOG}
    for name in sorted(READ_GRADE_BUT_MUTATING):
        assert name in KNOWN_CAPABILITIES, f"{name} is not in the catalog"
        assert grades[name] == "read", (
            f"{name} is allowlisted as read-grade-but-mutating but its grade is "
            f"{grades[name]!r}. Remove it from the allowlist -- at that grade "
            "the divergence no longer exists."
        )
        assert capability_mutates(name), f"{name} is allowlisted but does not mutate"


def test_no_policy_boundary_compares_the_grade_at_the_call_site() -> None:
    """The boundaries must ask capability_mutates(), not re-derive from grade.

    Comparing ``.grade`` to a literal is the exact construct this contract
    exists to prevent, and it is the construct a well-meaning simplification
    would reintroduce.
    """
    offenders: list[str] = []
    for module in POLICY_BOUNDARY_MODULES:
        path = _REPO_ROOT / module
        assert path.exists(), f"{module} moved; update POLICY_BOUNDARY_MODULES"
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            # Match `<anything>.grade <cmp> <constant>`
            if not isinstance(node, ast.Compare):
                continue
            left = node.left
            if isinstance(left, ast.Attribute) and left.attr == "grade":
                offenders.append(f"{module}:{node.lineno}")
        if "capability_mutates(" not in path.read_text():
            offenders.append(f"{module}: no capability_mutates() call remains")
    assert not offenders, (
        "These policy boundaries decide a write-vs-read operation from a "
        "capability's grade instead of capability_mutates(), which silently "
        f"mis-classifies any read-grade mutating capability: {offenders}"
    )
