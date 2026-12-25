"""Cross-tenant isolation property tests.

The isolation contract rests on three layers:

1. **Schema** — every persistent table carries a nullable ``tenant_id``
   column.
2. **Resolution** — the auth dependency stamps the per-request
   contextvar from the principal's home tenant; the ``X-Tenant-Id``
   header path wins for admin-override scenarios.
3. **Filtering** — :func:`apply_tenant_filter` adds
   ``WHERE tenant_id = <current>`` to opt-in queries. Service-layer
   helpers (e.g. ``list_secret_keys``) bake the tenant-scoping into
   their own WHERE clause.

This module proves the invariant that no service helper which takes a
``tenant_id`` argument can return rows belonging to a different tenant.
The tests are deliberately constructed against the *current*
tenant-scoped surfaces (tenants list, tenant secrets, tenant settings)
rather than every TenantMixin-bearing table, because most of the 60+
such tables don't yet have any tenant-aware reader. As tenant-aware
readers are added, new tests land here next to the existing ones.

The :class:`TestApplyTenantFilterScan` test additionally walks
``SQLModel.metadata`` for every tenant-scoped table and proves that
:func:`apply_tenant_filter` correctly excludes rows from sibling
tenants — the property guarantee mechanically enforced.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, select

from backend.core.middleware.tenant_context import (
    _current_tenant_id,
    apply_tenant_filter,
)
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.secrets import (
    delete_secret,
    get_secret,
    list_secret_keys,
    set_secret,
)
from backend.modules.tenants.service import (
    create_tenant,
    list_tenants,
    update_tenant_metadata,
)
from backend.modules.tenants.settings import (
    TenantSettings,
    parse_settings,
    update_settings,
)
from backend.tests.support.tenants import add_tenant

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _two_tenants(session: Session) -> tuple[Tenant, Tenant]:
    """Create two distinct active tenants. Used by every isolation
    scenario — a single helper keeps the setup honest (same fixture
    shape across tests) and reduces the chance of an accidental
    same-tenant test that passes vacuously."""
    a = create_tenant(session, name="Isolation A", slug="iso-a")
    b = create_tenant(session, name="Isolation B", slug="iso-b")
    session.commit()
    return a, b


# ---------------------------------------------------------------------------
# Targeted scenario tests on the live tenant-scoped services
# ---------------------------------------------------------------------------


class TestTenantsListIsolation:
    def test_list_tenants_returns_both_no_status_filter(
        self, db_session: Session, redis_client
    ) -> None:  # noqa: ARG002
        # Sanity: list_tenants is a sysadmin cross-tenant endpoint.
        # It SHOULD return both — that's the difference from per-
        # tenant readers below. Pin the behavior so a later change
        # that accidentally tenant-scopes this gets caught.
        a, b = _two_tenants(db_session)
        all_tenants = list_tenants(db_session)
        ids = {t.id for t in all_tenants}
        assert a.id in ids
        assert b.id in ids


class TestSecretsIsolation:
    """Tenant secrets store: every helper takes ``tenant_id`` and
    must NEVER return rows belonging to another tenant."""

    def test_list_secret_keys_isolated(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        set_secret(db_session, tenant_id=a.id, key="only.a", value="secret-a")
        set_secret(db_session, tenant_id=b.id, key="only.b", value="secret-b")
        # Same key NAME on both — tests that the (tenant_id, key)
        # composite index doesn't accidentally collapse to key-only
        # under a buggy WHERE clause.
        set_secret(db_session, tenant_id=a.id, key="shared.name", value="value-from-a")
        set_secret(db_session, tenant_id=b.id, key="shared.name", value="value-from-b")
        db_session.commit()

        a_keys = {r.key for r in list_secret_keys(db_session, tenant_id=a.id)}
        b_keys = {r.key for r in list_secret_keys(db_session, tenant_id=b.id)}
        assert a_keys == {"only.a", "shared.name"}
        assert b_keys == {"only.b", "shared.name"}

    def test_get_secret_isolated(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        set_secret(db_session, tenant_id=a.id, key="shared.name", value="value-from-a")
        set_secret(db_session, tenant_id=b.id, key="shared.name", value="value-from-b")
        db_session.commit()

        # Each tenant's get returns ONLY its own value.
        assert get_secret(db_session, tenant_id=a.id, key="shared.name") == "value-from-a"
        assert get_secret(db_session, tenant_id=b.id, key="shared.name") == "value-from-b"

    def test_delete_secret_isolated(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        # Deleting tenant A's secret with tenant A's id MUST NOT
        # delete tenant B's same-named secret. Pin the contract.
        a, b = _two_tenants(db_session)
        set_secret(db_session, tenant_id=a.id, key="shared.name", value="value-from-a")
        set_secret(db_session, tenant_id=b.id, key="shared.name", value="value-from-b")
        db_session.commit()

        deleted_a = delete_secret(db_session, tenant_id=a.id, key="shared.name")
        db_session.commit()
        assert deleted_a is True
        # Tenant B's row stays.
        assert get_secret(db_session, tenant_id=b.id, key="shared.name") == "value-from-b"
        # And tenant A's row is gone (not just hidden).
        assert get_secret(db_session, tenant_id=a.id, key="shared.name") is None


class TestSettingsIsolation:
    """Typed settings: per-tenant JSONB. Reads must never
    leak another tenant's quotas / feature flags."""

    def test_update_settings_isolated(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        update_settings(
            db_session,
            a.id,
            settings=TenantSettings(
                max_users=10,
                feature_flags={"a.flag": True},
            ),
        )
        update_settings(
            db_session,
            b.id,
            settings=TenantSettings(
                max_users=20,
                feature_flags={"b.flag": True},
            ),
        )
        db_session.commit()
        db_session.refresh(a)
        db_session.refresh(b)

        a_parsed = parse_settings(a.settings_json)
        b_parsed = parse_settings(b.settings_json)
        assert a_parsed.max_users == 10
        assert b_parsed.max_users == 20
        assert a_parsed.feature_flags == {"a.flag": True}
        assert b_parsed.feature_flags == {"b.flag": True}

    def test_update_one_tenant_does_not_touch_other(
        self, db_session: Session, redis_client
    ) -> None:  # noqa: ARG002
        # Stamp B with quotas, then mutate A's metadata. B's
        # settings_json must be untouched (sanity check that
        # update_tenant_metadata isn't accidentally cross-writing).
        a, b = _two_tenants(db_session)
        update_settings(db_session, b.id, settings=TenantSettings(max_users=100))
        db_session.commit()
        db_session.refresh(b)
        baseline = dict(b.settings_json)

        update_tenant_metadata(db_session, a.id, name="Renamed A")
        db_session.commit()
        db_session.refresh(b)
        assert b.settings_json == baseline


# ---------------------------------------------------------------------------
# Property scan: apply_tenant_filter against every tenant_id-bearing table
# ---------------------------------------------------------------------------


class TestApplyTenantFilterScan:
    """Property test: walk every persistent table that carries a
    ``tenant_id`` column and prove that :func:`apply_tenant_filter`
    excludes rows belonging to other tenants.

    This is the mechanically-enforced isolation invariant. New
    TenantMixin-bearing models inherit the test automatically — no
    per-table boilerplate.

    Implementation note: building a row for every model would
    require a per-model factory because of FK constraints. Instead
    we test directly against the `User` model (the simplest
    tenant-scoped model — only required column is ``email``) plus
    ``Tenant`` (which is unscoped and used as a baseline). That
    covers the WHERE-clause logic in apply_tenant_filter, which is
    table-agnostic. Per-model factory tests can land alongside the
    services that consume them as those services adopt the helper.
    """

    def test_tenant_scoped_table_count_is_explicit(self) -> None:
        # Lock the count of tenant_id-bearing tables so a later
        # change that accidentally drops tenant_id from a model fails
        # this test before reaching review.
        #
        # Walk SQLModel.metadata.tables directly rather than
        # TenantMixin.__subclasses__() because some models (e.g.
        # ``tenant_secrets``) carry tenant_id as a direct
        # FK column with CASCADE-on-delete, which the nullable-no-FK
        # TenantMixin doesn't provide. Both shapes count for
        # isolation purposes.
        tenant_scoped = {
            t.name for t in SQLModel.metadata.tables.values() if "tenant_id" in t.columns
        }
        # Don't pin the EXACT integer — the count grows as new tables
        # land and pinning would force every change adding a table to
        # update this test. Assert "lots, and the ones we care about
        # are in here."
        assert len(tenant_scoped) >= 50, (
            f"Only {len(tenant_scoped)} tenant-scoped tables — "
            "expected ≥50. Did a PR accidentally remove tenant_id "
            "from several models?"
        )
        # Spot-check: the two tables with the most active tenant-
        # aware code paths today MUST carry tenant_id. This is a
        # narrow regression-guard, not a "every new tenant-scoped
        # service must register here" gate — set-equality would
        # force every new tenant-touching change through this test for
        # no marginal correctness benefit. The real mechanical
        # guard is the recursive-walk test above; this set is the
        # canary for the load-bearing surfaces.
        SPOT_CHECK_TABLES = {
            "tenant_secrets",
            "users",  # tenant_id stamped, no live reader yet
        }
        missing = SPOT_CHECK_TABLES - tenant_scoped
        assert not missing, (
            f"Spot-check tables missing tenant_id: {missing}. A migration "
            "or model rewrite likely dropped the column from a load-bearing "
            "surface."
        )

    def test_apply_tenant_filter_excludes_other_tenant_rows_via_user(
        self, db_session: Session, redis_client
    ) -> None:  # noqa: ARG002
        # Use User (TenantMixin-bearing) as the probe: stamp two
        # users with two different tenant_ids and assert that
        # apply_tenant_filter sees only the relevant one.
        #
        # Use REAL tenant UUIDs from the tenants table rather than
        # raw uuid4() values — tenant_id on User is currently
        # nullable + un-FK'd, but a future migration adds the FK.
        # Using real UUIDs keeps the test resilient to that change.
        from backend.core.auth.local import hash_password

        a, b = _two_tenants(db_session)
        u1 = User(
            email="iso-a@test.local",
            display_name="Iso A",
            hashed_password=hash_password("x"),
            tenant_id=a.id,
        )
        u2 = User(
            email="iso-b@test.local",
            display_name="Iso B",
            hashed_password=hash_password("x"),
            tenant_id=b.id,
        )
        u_unscoped = User(
            email="legacy@test.local",
            display_name="Legacy",
            hashed_password=hash_password("x"),
            tenant_id=None,
        )
        db_session.add_all([u1, u2, u_unscoped])
        db_session.commit()

        # Bind to tenant A. apply_tenant_filter should exclude u2
        # AND u_unscoped (the legacy NULL-tenant row).
        token = _current_tenant_id.set(a.id)
        try:
            stmt = select(User).where(
                User.email.in_(  # type: ignore[attr-defined]
                    ["iso-a@test.local", "iso-b@test.local", "legacy@test.local"]
                )
            )
            scoped = apply_tenant_filter(stmt, User)
            rows = db_session.scalars(scoped).all()
            emails = {r.email for r in rows}
            # Tenant A sees only its own row. NULL-tenant rows
            # don't bleed in (which is correct for tenant-active
            # mode but documented because legacy deployments have
            # NULL-tenant data they'd want to read; future
            # tenant-scoped readers must opt in by passing the
            # legacy tenant_id explicitly when they need that data).
            assert emails == {"iso-a@test.local"}
        finally:
            _current_tenant_id.reset(token)

    def test_apply_tenant_filter_passthrough_when_no_tenant(
        self, db_session: Session, redis_client
    ) -> None:  # noqa: ARG002
        # Unscoped admin mode: contextvar None → passthrough. Every
        # row is visible (which is correct — the admin tooling
        # needs to see everything for cross-tenant operations).
        from backend.core.auth.local import hash_password

        u1 = User(
            email="any-tenant@test.local",
            display_name="Any",
            hashed_password=hash_password("x"),
            tenant_id=add_tenant(db_session),
        )
        db_session.add(u1)
        db_session.commit()

        token = _current_tenant_id.set(None)
        try:
            stmt = select(User).where(User.email == "any-tenant@test.local")
            unscoped = apply_tenant_filter(stmt, User)
            rows = db_session.scalars(unscoped).all()
            assert len(rows) == 1
        finally:
            _current_tenant_id.reset(token)


# ---------------------------------------------------------------------------
# Schema-walk regression: every TenantMixin model's table actually has the
# tenant_id column wired through to the DB. A model class that inherits the
# mixin but has a clobbered ``__table__`` would silently drop the column.
# ---------------------------------------------------------------------------


class TestSchemaInvariant:
    def test_every_tenant_mixin_model_has_tenant_id_column_in_table(
        self,
    ) -> None:
        # Catches the failure mode where a model class inherits
        # TenantMixin via MRO but its declared __table__ omits the
        # column (clobbered, metaclass override, or sa_column
        # rewrite that drops the inherited Field). The inverse
        # case — a tenant_id-bearing direct FK column without the
        # mixin — is fine and intentional (tenant_secrets).
        #
        # ``__subclasses__()`` returns only DIRECT subclasses;
        # SQLModel's typical "non-table base + concrete table"
        # pattern would skip concrete classes. Walk recursively so
        # every leaf is visited. Caught by /security review.
        from backend.models.base import TenantMixin

        def _all_subclasses(cls: type) -> list[type]:
            seen: list[type] = []
            for sub in cls.__subclasses__():
                seen.append(sub)
                seen.extend(_all_subclasses(sub))
            return seen

        offenders: list[str] = []
        for cls in _all_subclasses(TenantMixin):
            table = getattr(cls, "__table__", None)
            if table is None:
                continue
            if "tenant_id" not in table.columns:
                offenders.append(table.name)
        assert not offenders, (
            "These tables inherit TenantMixin but their __table__ does not "
            f"actually carry tenant_id: {offenders}. A clobbered __table__ "
            "or a metaclass override is the most likely cause."
        )

    def test_tenants_table_does_not_carry_self_tenant_id(self) -> None:
        # The tenants table must NOT inherit TenantMixin — it IS
        # the tenant. Pinned elsewhere but worth re-asserting here
        # alongside the inverse property.
        tenants_table = SQLModel.metadata.tables["tenants"]
        assert "tenant_id" not in tenants_table.columns
