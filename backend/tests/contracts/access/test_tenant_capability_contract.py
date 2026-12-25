"""The tenant scope must stay separated from the project scope, and stay coupled to is_admin.

Two independent hazards, both silent:

1. **Scope leakage.** The built-in project roles are composed by GRADE
   (``viewer`` = every read, ``editor`` adds every write, ``admin`` adds every
   govern). A tenant-scoped capability that forgot ``scope="tenant"`` would join
   that composition and every ordinary project member would gain an
   administrative name. Nothing else would fail: the catalog contract checks name
   shape, and the route population lock only sees capabilities that gate a route.

2. **A snapshot nobody maintains.** ``users.is_admin`` and the ``tenant_admin``
   grant are two records of one authority. Migration 0446 created the second from
   the first. Once a route reads the grant, an uncoupled writer of the boolean
   diverges in the PERMISSIVE direction -- clearing ``is_admin`` stops revoking
   anything. So the writers are enumerated here and the list may only shrink.
"""

from __future__ import annotations

import ast
import pathlib

from backend.core.authz.builtin_roles import (
    BUILTIN_ROLE_CAPABILITIES,
    BUILTIN_TENANT_ROLE_KEY,
    PROJECT_SCOPED_CAPABILITIES,
)
from backend.core.authz.capabilities import (
    CAPABILITY_CATALOG,
    KNOWN_CAPABILITIES,
    PROJECT_CAPABILITIES,
    TENANT_CAPABILITIES,
)

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]

# Every production site that assigns ``users.is_admin`` on a User row. Each must
# call sync_tenant_admin_grant in the same transaction. SHRINK ONLY -- a new entry
# means a new writer, and it has to be coupled or justified in review.
IS_ADMIN_WRITERS: frozenset[str] = frozenset(
    {
        "backend/api/admin_users/update.py",
        "backend/enterprise/auth/oidc/provider.py",
        "backend/enterprise/scim/groups/grants.py",
        "backend/modules/tenants/onboarding.py",
        "backend/modules/tenants/organization.py",
    }
)

# Create the very first operator on an empty deployment. Each is NULL-tenant by
# construction, and a NULL-tenant admin is a system operator who deliberately
# holds no grant, so there is nothing to sync.
_WRITERS_WITH_NO_GRANT_TO_SYNC: frozenset[str] = frozenset(
    {"backend/core/auth/bootstrap_admin.py", "backend/core/auth/initial_setup.py"}
)

# Modules that touch is_admin only to set it to the literal False (SAML and SCIM
# provisioning, which never promote). Listed for discoverability, but the
# exemption is ENFORCED by _only_ever_sets_is_admin_false, not by this list -- so
# the day one of them starts passing a variable, it is treated as a real writer.
_WRITERS_THAT_ONLY_CREATE_NON_ADMINS: frozenset[str] = frozenset(
    {
        "backend/enterprise/auth/saml.py",
        "backend/enterprise/scim/service.py",
    }
)


def test_the_two_scopes_partition_the_catalog() -> None:
    assert PROJECT_CAPABILITIES | TENANT_CAPABILITIES == KNOWN_CAPABILITIES
    assert not (PROJECT_CAPABILITIES & TENANT_CAPABILITIES)


def test_no_tenant_capability_reaches_a_project_role() -> None:
    """The leak this file exists for."""
    for key in ("viewer", "editor", "admin"):
        leaked = sorted(BUILTIN_ROLE_CAPABILITIES[key] & TENANT_CAPABILITIES)
        assert not leaked, (
            f"The built-in project role {key!r} holds tenant-scoped capabilities "
            f"{leaked}. A project grant must never carry tenant authority; the "
            'usual cause is a catalog entry missing scope="tenant".'
        )


def test_no_project_capability_reaches_the_tenant_role() -> None:
    leaked = sorted(BUILTIN_ROLE_CAPABILITIES[BUILTIN_TENANT_ROLE_KEY] & PROJECT_CAPABILITIES)
    assert not leaked, (
        f"{BUILTIN_TENANT_ROLE_KEY} holds project-scoped capabilities {leaked}. "
        "Project authority comes from a project role, so this would make a tenant "
        "grant a second, invisible way to reach project data."
    )


def test_tenant_admin_holds_every_tenant_capability() -> None:
    """This is what makes a require_admin conversion population-preserving.

    Every ``require_admin`` route admits exactly ``users.is_admin``; 0446 grants
    those users ``tenant_admin``. If ``tenant_admin`` did not hold all of them,
    converting a route to the missing one would lock out every tenant admin --
    the member lockout on an administrative surface.
    """
    assert BUILTIN_ROLE_CAPABILITIES[BUILTIN_TENANT_ROLE_KEY] == TENANT_CAPABILITIES


def test_the_project_admin_identity_still_holds() -> None:
    """Contract 8, restated against the narrowed PROJECT_SCOPED_CAPABILITIES."""
    assert BUILTIN_ROLE_CAPABILITIES["admin"] == PROJECT_SCOPED_CAPABILITIES
    assert (
        BUILTIN_ROLE_CAPABILITIES["viewer"]
        <= BUILTIN_ROLE_CAPABILITIES["editor"]
        <= BUILTIN_ROLE_CAPABILITIES["admin"]
    )


def test_every_tenant_capability_declares_the_tenant_scope() -> None:
    for spec in CAPABILITY_CATALOG:
        if str(spec.name).startswith(("tenant.", "security.")):
            assert spec.scope == "tenant", (
                f"{spec.name} is named as tenant administration but declares "
                f"scope={spec.scope!r}, so it would be composed into the project "
                "built-ins by grade."
            )


def _is_admin_writing_functions(path: pathlib.Path) -> dict[str, ast.AST]:
    """Every function in this module that makes a User row an admin.

    Two shapes, and missing the second is what let a writer slip through:

    * ``user.is_admin = ...`` -- attribute assignment.
    * ``User(is_admin=..., ...)`` -- construction. Matched on the ``User`` callee
      specifically, because matching any ``is_admin=`` keyword would flag every
      ``AuthUser`` built in the codebase, which is a request-scoped principal and
      not a row.

    Returned per FUNCTION, not per file. A file-level check passed
    ``enterprise/auth/oidc/provider.py`` because one code path in it called the
    sync while the invitation path -- the one that runs when the admin-group env
    var is unset -- did not.
    """
    tree = ast.parse(path.read_text())
    writers: dict[str, ast.AST] = {}
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(fn):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Attribute) and target.attr == "is_admin":
                        # This exact assignment only narrows an in-memory AuthUser.
                        # Other writes in the same function/file still require sync.
                        if (
                            path == _REPO_ROOT / "backend/core/agent/authorized_tools.py"
                            and fn.name == "agent_principal"
                            and ast.unparse(node)
                            == "auth_user.is_admin = auth_user.is_admin and row.is_admin"
                        ):
                            continue
                        writers[fn.name] = fn
            elif isinstance(node, ast.Call):
                callee = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if callee != "User":
                    continue
                if any(kw.arg == "is_admin" for kw in node.keywords):
                    writers[fn.name] = fn
    return writers


def _only_ever_sets_is_admin_false(fn: ast.AST) -> bool:
    """True when every ``is_admin`` this function writes is the literal ``False``.

    Such a function creates a non-admin, so no grant can be owed and there is
    nothing to reconcile. This is checked rather than taken on trust: exempting
    those writers BY NAME would keep passing the day someone changes the literal
    to a variable, which is precisely when the exemption stops being true.
    """
    saw_any = False
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Attribute) and target.attr == "is_admin":
                    saw_any = True
                    if not (isinstance(node.value, ast.Constant) and node.value.value is False):
                        return False
        elif isinstance(node, ast.Call):
            callee = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if callee != "User":
                continue
            for kw in node.keywords:
                if kw.arg != "is_admin":
                    continue
                saw_any = True
                if not (isinstance(kw.value, ast.Constant) and kw.value.value is False):
                    return False
    return saw_any


def _calls_sync(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        callee = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if callee == "sync_tenant_admin_grant":
            return True
    return False


def _assigns_is_admin_on_a_row(path: pathlib.Path) -> bool:
    return bool(_is_admin_writing_functions(path))


def _production_files() -> list[pathlib.Path]:
    skip = {"tests", "__pycache__", ".venv", "node_modules", "migrations", "scripts"}
    return [
        p
        for p in (_REPO_ROOT / "backend").rglob("*.py")
        if not any(part in skip for part in p.relative_to(_REPO_ROOT).parts)
    ]


def test_no_unlisted_writer_assigns_is_admin() -> None:
    found = {
        str(p.relative_to(_REPO_ROOT)) for p in _production_files() if _assigns_is_admin_on_a_row(p)
    }
    non_admin_only = {
        rel
        for rel in found
        if all(
            _only_ever_sets_is_admin_false(fn)
            for fn in _is_admin_writing_functions(_REPO_ROOT / rel).values()
        )
    }
    unlisted = sorted(found - IS_ADMIN_WRITERS - _WRITERS_WITH_NO_GRANT_TO_SYNC - non_admin_only)
    assert not unlisted, (
        "These modules assign users.is_admin and are not listed as writers, so "
        "nothing guarantees they keep the tenant_admin grant in step. Either call "
        "sync_tenant_admin_grant in the same transaction and add them to "
        f"IS_ADMIN_WRITERS, or justify the exemption: {unlisted}"
    )


def test_every_FUNCTION_that_writes_is_admin_calls_the_sync() -> None:
    """Per function, not per file.

    A file-level substring check is what let the OIDC provider pass: one code path
    in it synced, and the invitation-based admin path -- the one that runs when
    LODGE_OIDC_ADMIN_GROUPS is unset -- did not.
    """
    offenders: list[str] = []
    for rel in sorted(IS_ADMIN_WRITERS):
        path = _REPO_ROOT / rel
        for name, fn in sorted(_is_admin_writing_functions(path).items()):
            if not _calls_sync(fn):
                offenders.append(f"{rel}:{name}")
    assert not offenders, (
        "These functions make a User row an admin without calling "
        "sync_tenant_admin_grant in the same transaction, so clearing the boolean "
        f"will not revoke the tenant grant administrative routes read: {offenders}"
    )


def test_the_writer_list_has_no_stale_entries() -> None:
    """A listed file that no longer writes is_admin would stop the ratchet biting."""
    stale = sorted(
        rel
        for rel in IS_ADMIN_WRITERS
        if not _assigns_is_admin_on_a_row(_REPO_ROOT / rel)
        and "is_admin" not in (_REPO_ROOT / rel).read_text()
    )
    assert not stale, f"Listed as is_admin writers but no longer write it: {stale}"


def test_a_custom_role_cannot_mix_the_two_scopes() -> None:
    """The leak the built-in separation prevents, arriving through custom roles.

    For built-ins, scope separation is structural: their capability sets are
    computed from the catalog's own ``scope`` field. A CUSTOM role's list is
    caller-supplied, so ``create_role`` is the only thing standing between an
    operator and a project-scoped role holding ``tenant.user.manage`` -- which
    would make a grant on ONE project confer authority over the whole tenant.

    One direction only. A TENANT-scoped role holding project capabilities is the
    intended way to grant someone editor across every project in a tenant, and
    five existing tests encode that intent -- the first version of this check
    refused both directions and broke all five.

    That intent is not live yet, and this is the wrong place to imply otherwise:
    ``resolve_project_authz`` does not read ``tenant_role_grants`` at all, and its
    own module docstring records the fold as deferred. A tenant role's project
    capabilities currently confer nothing.

    No router calls ``create_role`` yet, which is precisely why this is pinned
    now: the tests above would keep passing on the day a custom-role API ships.
    """
    import pytest

    from backend.core.authz.capabilities import KNOWN_CAPABILITIES
    from backend.modules.permissions.role_definitions import (
        RoleNotAssignableError,
        _require_capabilities_match_scope,
    )

    # Exercise the rule rather than grepping create_role's source. The
    # source-substring version could not have caught the real gap, which was that
    # update_role never called the check at all.
    tenant_cap = "tenant.user.manage"
    project_cap = "project.read"
    assert {tenant_cap, project_cap} <= set(KNOWN_CAPABILITIES)

    with pytest.raises(RoleNotAssignableError):
        _require_capabilities_match_scope(frozenset({project_cap, tenant_cap}), "project")

    # The permitted direction, and the clean cases.
    _require_capabilities_match_scope(frozenset({project_cap, tenant_cap}), "tenant")
    _require_capabilities_match_scope(frozenset({project_cap}), "project")
    _require_capabilities_match_scope(frozenset({tenant_cap}), "tenant")

    with pytest.raises(RoleNotAssignableError):
        _require_capabilities_match_scope(frozenset({project_cap}), "galaxy")


def test_both_role_writers_apply_the_scope_check() -> None:
    """create_role had it; update_role did not, which made it bypassable.

    Create a clean project role, then update it with a tenant capability, and the
    rule the create path enforces is simply skipped. Asserted on the source
    because calling these needs a database -- but per FUNCTION, so the helper
    merely existing in the module is not enough.
    """
    import inspect

    from backend.modules.permissions import role_definitions

    for fn in (role_definitions.create_role, role_definitions.update_role):
        source = inspect.getsource(fn)
        assert "_require_capabilities_match_scope(" in source, (
            f"{fn.__name__} does not apply the project/tenant scope check, so the "
            "rule can be bypassed by routing the write through it"
        )


def test_no_custom_role_can_hold_a_reserved_capability() -> None:
    """``tenant.administer`` makes its holder an administrator.

    It reaches a principal only through ``users.is_admin`` or the built-in
    tenant_admin role. Both role writers must refuse it, or an operator could
    compose a "narrow" role that is an administrator in all but name.
    """
    import inspect

    import pytest

    from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
    from backend.core.authz.capabilities import RESERVED_CAPABILITIES, TENANT_CAPABILITIES
    from backend.modules.permissions import role_definitions
    from backend.modules.permissions.role_definitions import (
        RoleNotAssignableError,
        _require_no_reserved_capabilities,
    )

    assert "tenant.administer" in RESERVED_CAPABILITIES
    assert RESERVED_CAPABILITIES <= TENANT_CAPABILITIES
    assert RESERVED_CAPABILITIES <= BUILTIN_ROLE_CAPABILITIES["tenant_admin"]

    with pytest.raises(RoleNotAssignableError):
        _require_no_reserved_capabilities(frozenset({"tenant.administer", "tenant.user.read"}))
    _require_no_reserved_capabilities(frozenset({"tenant.user.read"}))

    for fn in (role_definitions.create_role, role_definitions.update_role):
        assert "_require_no_reserved_capabilities(" in inspect.getsource(fn), (
            f"{fn.__name__} does not refuse reserved capabilities"
        )
