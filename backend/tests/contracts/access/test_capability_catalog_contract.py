"""Capability catalog drift guards.

The catalog is the vocabulary every authorization decision is expressed in, so
its shape is architecture, not preference. These guards fail when a change to
the catalog would alter what an existing grant means.

The load-bearing one is :func:`test_builtin_role_capability_sets_form_a_chain`.
Project authorization replaced ``max(ROLE_RANK[...])`` with a set union, and
those two agree only while the built-in sets are totally ordered by inclusion.
Break the chain and every existing ``viewer``/``editor``/``admin`` grant
silently changes meaning.

Gate call sites are guarded separately, in
``test_legacy_project_role_gate_contract``: it ratchets role-string gates down and
checks that every capability literal names a real catalog entry. The reverse
direction, every capability having a gate, is not enforceable until the remaining
domains migrate.
"""

from __future__ import annotations

import pytest

from backend.core.authz.builtin_roles import (
    BUILTIN_ROLE_CAPABILITIES,
    BUILTIN_ROLE_KEYS,
    BUILTIN_ROLE_LABELS,
    BUILTIN_TENANT_ROLE_KEY,
    PROJECT_SCOPED_CAPABILITIES,
    grants_project_read_for,
    public_label_for,
)
from backend.core.authz.capabilities import (
    ASSET_SCOPED_CAPABILITIES,
    CAPABILITY_CATALOG,
    CAPABILITY_NAME_PATTERN,
    CAPABILITY_SPECS,
    KNOWN_CAPABILITIES,
    PROJECT_CAPABILITIES,
    TENANT_CAPABILITIES,
    Capability,
    UnknownCapabilityError,
    capabilities_by_grade,
    coerce_capability_list,
    validate_capability_list,
)

pytestmark = pytest.mark.contract

_GRADES = ("read", "write", "govern")


def test_capability_names_are_well_formed_and_unique() -> None:
    names = [spec.name for spec in CAPABILITY_CATALOG]
    assert len(names) == len(set(names)), "duplicate capability name in the catalog"
    for name in names:
        assert CAPABILITY_NAME_PATTERN.match(name), f"malformed capability name: {name!r}"
    assert set(names) == {member.value for member in Capability}, (
        "Capability enum and CAPABILITY_CATALOG disagree; every enum member needs a spec"
    )


def test_every_capability_declares_a_known_grade() -> None:
    for spec in CAPABILITY_CATALOG:
        assert spec.grade in _GRADES, f"{spec.name} has grade {spec.grade!r}"
        assert spec.description.strip(), f"{spec.name} has no operator-facing description"
        assert spec.description.strip().endswith("."), (
            f"{spec.name} description should read as a sentence; it is shown as "
            "checkbox help text in the role editor"
        )


def test_grades_partition_the_catalog() -> None:
    """No capability may be in two grades, and none may be in none of them.

    Checked per SCOPE, because ``capabilities_by_grade`` is scope-filtered: the
    project built-ins are composed from it, and a tenant capability reachable
    through that composition would land in every project viewer's set. Asserting
    the union against the whole catalog would be the weaker statement anyway --
    it would pass while a capability sat in the wrong scope.
    """
    for scope, expected in (("project", PROJECT_CAPABILITIES), ("tenant", TENANT_CAPABILITIES)):
        by_grade = {grade: capabilities_by_grade(grade, scope=scope) for grade in _GRADES}
        union: frozenset[str] = frozenset().union(*by_grade.values())
        assert union == expected, f"{scope}-scoped capabilities are not covered by the grades"
        total = sum(len(names) for names in by_grade.values())
        assert total == len(expected), f"a {scope} capability appears in more than one grade"

    # And the two scopes together are the whole catalog, with nothing in both.
    assert PROJECT_CAPABILITIES | TENANT_CAPABILITIES == KNOWN_CAPABILITIES
    assert not (PROJECT_CAPABILITIES & TENANT_CAPABILITIES)


def test_builtin_role_capability_sets_form_a_chain() -> None:
    """viewer ⊆ editor ⊆ admin, and admin holds everything a project role can.

    This is what makes the union-based resolver behave identically to the rank
    comparison it replaced, for every grant that involves only built-in roles.
    """
    viewer = BUILTIN_ROLE_CAPABILITIES["viewer"]
    editor = BUILTIN_ROLE_CAPABILITIES["editor"]
    admin = BUILTIN_ROLE_CAPABILITIES["admin"]

    assert viewer < editor < admin, "built-in roles must be strictly increasing"
    assert admin == PROJECT_SCOPED_CAPABILITIES
    # The tenant role is a built-in with a capability set but is NOT part of the
    # project chain: it is not ordered against viewer/editor/admin and must never
    # be grantable as a project role. Subtracted by name so a second unexpected
    # key still fails here.
    assert set(BUILTIN_ROLE_CAPABILITIES) - {BUILTIN_TENANT_ROLE_KEY} == set(BUILTIN_ROLE_KEYS)
    assert set(BUILTIN_ROLE_LABELS) - {BUILTIN_TENANT_ROLE_KEY} == set(BUILTIN_ROLE_KEYS)
    tenant = BUILTIN_ROLE_CAPABILITIES[BUILTIN_TENANT_ROLE_KEY]
    assert not (tenant & admin), (
        "the tenant role and the project admin role must share no capability; "
        "otherwise one grant would confer authority in the other scope"
    )


def test_builtin_public_labels_match_the_product_surface() -> None:
    """The product shows two roles. Which one a built-in maps to is a contract.

    ``backend/tests/contracts/access/test_project_access_surface_contract.py``
    asserts a plain member's ``/api/projects`` row reads ``role == "member"``,
    so viewer and editor must both label as "member" and only admin as "admin".
    """
    assert public_label_for(BUILTIN_ROLE_CAPABILITIES["viewer"]) == "member"
    assert public_label_for(BUILTIN_ROLE_CAPABILITIES["editor"]) == "member"
    assert public_label_for(BUILTIN_ROLE_CAPABILITIES["admin"]) == "admin"
    assert public_label_for(frozenset()) == "member"


def test_every_builtin_role_can_open_the_project() -> None:
    for key in BUILTIN_ROLE_KEYS:
        assert grants_project_read_for(BUILTIN_ROLE_CAPABILITIES[key]), key
    assert not grants_project_read_for(frozenset())


def test_asset_scoped_capabilities_cannot_carry_project_governance() -> None:
    """A per-asset override must never be a route to project-wide authority.

    ``asset_permissions`` grants a role on one asset. If such a role could hold
    ``project.member.manage`` or a schema/merge capability, sharing a single
    document would hand over the project.
    """
    governing = capabilities_by_grade("govern")
    leaked = sorted(ASSET_SCOPED_CAPABILITIES & governing)
    assert not leaked, f"asset-scoped capabilities must not be governing: {leaked}"

    for name in ASSET_SCOPED_CAPABILITIES:
        assert CAPABILITY_SPECS[name].domain in {"asset", "ontology_data"}, (
            f"{name} is asset-scoped but is not an asset or ontology-data capability"
        )


def test_write_path_rejects_unknown_capabilities() -> None:
    with pytest.raises(UnknownCapabilityError):
        validate_capability_list(["project.read", "not.a.capability"])
    with pytest.raises(UnknownCapabilityError):
        validate_capability_list([None])  # type: ignore[list-item]
    assert validate_capability_list([" Project.Read ", "project.read"]) == ["project.read"]


def test_read_path_narrows_instead_of_widening_or_raising() -> None:
    """A retired capability still stored in a tenant's role must shrink it.

    Roles are operator data and outlive the catalog. On the read path an
    unrecognized grant is no grant — never an error, and never a wildcard.
    """
    assert coerce_capability_list(["project.read", "retired.capability"]) == frozenset(
        {"project.read"}
    )
    assert coerce_capability_list(None) == frozenset()
    assert coerce_capability_list("project.read") == frozenset()
    assert coerce_capability_list([1, True, ""]) == frozenset()


def test_capability_lookup_accepts_plain_strings() -> None:
    """Stored and wire values are plain strings, not enum members.

    ``Capability`` is a ``StrEnum`` so it hashes as ``str``; if it ever became a
    plain ``Enum``, every lookup by stored value would silently miss and the
    engine would deny everything.
    """
    assert "project.read" in KNOWN_CAPABILITIES
    assert CAPABILITY_SPECS["project.read"].domain == "project"
    assert Capability.PROJECT_READ == "project.read"
    assert hash(Capability.PROJECT_READ) == hash("project.read")
