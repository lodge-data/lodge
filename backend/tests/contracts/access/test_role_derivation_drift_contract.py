"""Drift guards for role data that is stored in two places.

Two facts about a role are duplicated by necessity, and each duplicate is a
place they can disagree:

``public_label`` and ``grants_project_read`` are stored on the row but derived
from the capability set, so project listing and member serialization stay one
query. If a write path forgets to recompute them, a project silently stops being
listed, or an admin renders as a plain member.

Migration ``0439`` seeds the built-in roles in raw SQL, because a migration must
not import application code that will keep changing after the revision ships.
That means the labels and derived values it writes are a copy of the ones in
:mod:`backend.core.authz.builtin_roles`, and nothing but this test stops the two
from drifting apart, leaving pre-0439 tenants with stale rows while new tenants
get correct ones.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from backend.core.authz.builtin_roles import (
    BUILTIN_ROLE_CAPABILITIES,
    BUILTIN_ROLE_KEYS,
    BUILTIN_ROLE_LABELS,
    capabilities_for,
    grants_project_read_for,
    public_label_for,
)

pytestmark = pytest.mark.contract

MIGRATION_PATH = (
    Path(__file__).resolve().parents[4]
    / "backend"
    / "migrations"
    / "versions"
    / "0439_role_definitions.py"
)


def _load_migration() -> ModuleType:
    """Import the migration by path.

    Alembic version files are not importable as a package, and their filenames
    are not valid module names, so this loads it directly rather than reparsing
    the source with a regex.
    """
    spec = importlib.util.spec_from_file_location("migration_0439", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_migration_seeds_match_the_builtin_role_definitions() -> None:
    migration = _load_migration()
    seeded = {
        key: (name, description, public_label)
        for key, name, description, public_label in migration._BUILTINS
    }

    assert set(seeded) == set(BUILTIN_ROLE_KEYS), (
        "migration 0439 seeds a different set of built-in roles than the code defines"
    )

    for key, (name, description, public_label) in seeded.items():
        expected_name, expected_description = BUILTIN_ROLE_LABELS[key]
        assert (name, description) == (expected_name, expected_description), (
            f"migration 0439 seeds {key!r} with labels that no longer match "
            "BUILTIN_ROLE_LABELS; tenants seeded before and after this revision "
            "would show different names for the same role"
        )
        capabilities = capabilities_for(builtin=True, key=key, stored=None)
        assert public_label == public_label_for(capabilities), (
            f"migration 0439 hardcodes public_label={public_label!r} for {key!r}, "
            f"but its capability set now derives {public_label_for(capabilities)!r}"
        )


def test_migration_hardcodes_grants_project_read_only_where_it_holds() -> None:
    """0439 writes ``grants_project_read = true`` for every built-in.

    That is correct only while all three built-ins hold ``project.read``. If a
    built-in ever loses it, the migration has to derive the column instead of
    asserting it.
    """
    for key in BUILTIN_ROLE_KEYS:
        capabilities = capabilities_for(builtin=True, key=key, stored=None)
        assert grants_project_read_for(capabilities), (
            f"built-in {key!r} no longer grants project.read, so migration 0439's "
            "hardcoded grants_project_read = true is now wrong for it"
        )


def test_derived_columns_have_exactly_one_writer() -> None:
    """Both derived values are stamped in one function, not at each call site.

    Three write paths (seed, create, update) have to agree forever; routing them
    through ``stamp_derived_columns`` is what makes that structural instead of
    remembered.
    """
    source = (
        Path(__file__).resolve().parents[4]
        / "backend"
        / "modules"
        / "permissions"
        / "role_definitions.py"
    ).read_text()

    for attribute in ("public_label", "grants_project_read"):
        assignments = source.count(f"role.{attribute} = ")
        assert assignments == 1, (
            f"{attribute} is assigned {assignments} times in role_definitions.py; "
            "it must be written only by stamp_derived_columns"
        )
        assert f"{attribute}=" not in source.split("def stamp_derived_columns")[0], (
            f"{attribute} is passed as a constructor kwarg somewhere above "
            "stamp_derived_columns, which bypasses the single writer"
        )


def test_builtin_capability_sets_are_never_stored() -> None:
    """A built-in row stores ``[]``; its set comes from code.

    Storing them would be a second source of truth that wins or loses depending
    on which reader you ask, and would need a data migration per capability.
    """
    for key in BUILTIN_ROLE_KEYS:
        from_code = capabilities_for(builtin=True, key=key, stored=None)
        assert from_code == BUILTIN_ROLE_CAPABILITIES[key]
        # A stored list must be ignored entirely for a built-in.
        with_junk = capabilities_for(builtin=True, key=key, stored=["project.read"])
        assert with_junk == from_code, (
            "a stored capability list must never influence a built-in role"
        )


def test_tenant_admin_backfill_writes_the_derived_columns() -> None:
    """Migration 0642's tenant_admin rows carry what the code derives."""
    from backend.core.authz.builtin_roles import BUILTIN_TENANT_ROLE_KEY

    path = MIGRATION_PATH.with_name("0642_seed_missing_tenant_admin_roles.py")
    spec = importlib.util.spec_from_file_location("migration_0642", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    capabilities = BUILTIN_ROLE_CAPABILITIES[BUILTIN_TENANT_ROLE_KEY]
    assert module.PUBLIC_LABEL == public_label_for(capabilities)
    assert module.GRANTS_PROJECT_READ == grants_project_read_for(capabilities)
    name, description = BUILTIN_ROLE_LABELS[BUILTIN_TENANT_ROLE_KEY]
    assert (module.NAME, module.DESCRIPTION) == (name, description)
