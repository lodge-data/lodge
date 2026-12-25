"""A purge removes the rows the application's models do not describe.

``lodge_private`` tables, public tables created by raw SQL, rows keyed only by
a tenant's project, and rows that reference the tenant only through a foreign
key are all found in the catalog. The runtime role cannot even read
``lodge_private``, so the rows are seeded and checked as the schema owner and
committed, and the purge runs as the runtime role with real commits, as the
scheduled task does.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone

import pytest
from sqlalchemy import Engine, text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants import organization_purge
from backend.modules.tenants.lifecycle import RETAINED_ON_PURGE
from backend.tests.support.database_fixtures import FIXTURE_READER, ensure_fixture_reader

pytestmark = pytest.mark.integration


class _NoFiles:
    def list(self, prefix: str = "") -> Iterator[str]:
        return iter(())

    def delete(self, key: str) -> None:
        raise AssertionError(f"no stored file was expected, got {key}")


@dataclass(frozen=True)
class _Org:
    tenant: uuid.UUID
    user: uuid.UUID
    project: uuid.UUID


def _organization(owner: Session, label: str) -> _Org:
    suffix = uuid.uuid4().hex[:8]
    tenant = Tenant(name=f"{label} {suffix}", slug=f"{label.lower()}-{suffix}", plan="free")
    owner.add(tenant)
    owner.flush()
    user = User(
        id=uuid.uuid4(),
        email=f"{label.lower()}-{suffix}@example.com",
        display_name=label,
        is_active=True,
        tenant_id=tenant.id,
    )
    owner.add(user)
    owner.flush()
    project = Project(name=f"{label} project", owner_id=user.id, tenant_id=tenant.id)
    owner.add(project)
    owner.commit()
    return _Org(tenant.id, user.id, project.id)


def _seed(owner: Session, org: _Org) -> uuid.UUID:
    """One row in each kind of table the models miss; returns the review id."""
    params = {"tenant": org.tenant, "user": org.user, "project": org.project}
    # A public table created by raw SQL, keyed by tenant, with no foreign key.
    owner.execute(
        text(
            "INSERT INTO tenant_backfill_ledger (table_name, row_key, tenant_id, reason) "
            "VALUES ('purge_test', '{}'::jsonb, :tenant, 'purge test')"
        ),
        params,
    )
    # A lodge_private table keyed by tenant, with no foreign key.
    owner.execute(
        text(
            "INSERT INTO lodge_private.tenant_read_receipts "
            "(backend_pid, transaction_id, actor_id, tenant_id, capability, expires_at) "
            "VALUES (1, 'purge-test', :user, :tenant, 'purge.test', now() + interval '1 hour')"
        ),
        params,
    )
    # A lodge_private queue keyed only by project, with no foreign key.
    owner.execute(
        text(
            "INSERT INTO lodge_private.read_input_changes (project_id, input) "
            "VALUES (:project, 'purge.test')"
        ),
        params,
    )
    # A lodge_private row with no tenant or project column, reachable only
    # through its foreign key to a tenant row.
    review = uuid.uuid4()
    owner.execute(
        text(
            "INSERT INTO lodge_private.resolution_input_reviews "
            "(id, project_id, tenant_id, rule_id, revision_id, requested_by, "
            "revision_snapshot, preview_work_id) "
            "VALUES (:review, :project, :tenant, :rule, :revision, :user, '{}'::jsonb, :work)"
        ),
        {**params, "review": review, "rule": uuid.uuid4(), "revision": uuid.uuid4()}
        | {"work": uuid.uuid4()},
    )
    owner.execute(
        text(
            "INSERT INTO lodge_private.resolution_review_inputs "
            "(review_id, target_kind, target_id, facts) "
            "VALUES (:review, 'entity', :target, '{}'::jsonb)"
        ),
        {"review": review, "target": uuid.uuid4()},
    )
    owner.commit()
    return review


def _count(owner: Session, sql: str, **params: object) -> int:
    return int(owner.execute(text(sql), params).scalar_one())


def _remove(owner_engine: Engine, tenant_id: uuid.UUID) -> None:
    """Delete a tenant left behind by a failed assertion, as the owner."""
    with Session(owner_engine) as owner:
        tenant = owner.get(Tenant, tenant_id)
        if tenant is None:
            return
        tenant.status = "deleted"
        tenant.deleted_at = tenant.deleted_at or datetime.now(timezone.utc)
        tenant.purge_claimed_at = datetime.now(timezone.utc)
        owner.add(tenant)
        owner.flush()
        owner.execute(
            text("SELECT lodge_purge_tenant_rows(:tenant, :retained)"),
            {"tenant": tenant_id, "retained": sorted(RETAINED_ON_PURGE)},
        )
        owner.commit()


def test_purge_removes_rows_in_private_raw_sql_and_foreign_key_only_tables(
    engine: Engine, owner_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(organization_purge, "get_object_storage", _NoFiles)
    with Session(owner_engine) as owner:
        leaving = _organization(owner, "Leaving")
        staying = _organization(owner, "Staying")
    policy = uuid.uuid4()
    try:
        with Session(owner_engine) as owner:
            review = _seed(owner, leaving)
            _seed(owner, staying)
            # A deployment record naming a member of the deleted organization.
            owner.execute(
                text(
                    "INSERT INTO asset_materialization_policies "
                    "(id, created_at, updated_at, asset_key, enabled, created_by) "
                    "VALUES (:id, now(), now(), 'purge-test', true, :user)"
                ),
                {"id": policy, "user": leaving.user},
            )
            tenant = owner.get(Tenant, leaving.tenant)
            assert tenant is not None
            tenant.status = "deleted"
            tenant.deleted_at = datetime.now(timezone.utc)
            owner.add(tenant)
            owner.commit()

        ensure_fixture_reader(owner_engine)
        with principal_scope(FIXTURE_READER), Session(engine) as session:
            result = organization_purge.purge_organization(session, leaving.tenant)

        assert result.deleted_per_table["tenant_backfill_ledger"] == 1
        assert result.deleted_per_table["lodge_private.tenant_read_receipts"] == 1
        assert result.deleted_per_table["lodge_private.read_input_changes"] >= 1
        assert result.deleted_per_table["lodge_private.resolution_review_inputs"] == 1
        with Session(owner_engine) as owner:
            assert owner.get(Tenant, leaving.tenant) is None
            counts = owner.execute(
                text("SELECT lodge_tenant_row_counts(:tenant, CAST(:projects AS uuid[]), :kept)"),
                {
                    "tenant": leaving.tenant,
                    "projects": [str(leaving.project)],
                    "kept": sorted(RETAINED_ON_PURGE),
                },
            ).scalar_one()
            assert counts["remaining"] == {}
            assert (
                _count(
                    owner,
                    "SELECT count(*) FROM lodge_private.resolution_review_inputs "
                    "WHERE review_id = :review",
                    review=review,
                )
                == 0
            )
            # The deployment record stays and no longer names the deleted member.
            assert (
                _count(
                    owner,
                    "SELECT count(*) FROM asset_materialization_policies "
                    "WHERE id = :id AND created_by IS NULL",
                    id=policy,
                )
                == 1
            )
            # The neighbor's rows are untouched.
            for table in (
                "tenant_backfill_ledger",
                "lodge_private.tenant_read_receipts",
                "lodge_private.resolution_input_reviews",
            ):
                assert (
                    _count(
                        owner,
                        f"SELECT count(*) FROM {table} WHERE tenant_id = :t",
                        t=staying.tenant,
                    )
                    == 1
                )
            assert (
                _count(
                    owner,
                    "SELECT count(*) FROM lodge_private.read_input_changes WHERE project_id = :p",
                    p=staying.project,
                )
                >= 1
            )
    finally:
        with Session(owner_engine) as owner:
            owner.execute(
                text("DELETE FROM asset_materialization_policies WHERE id = :id"), {"id": policy}
            )
            owner.commit()
        _remove(owner_engine, leaving.tenant)
        _remove(owner_engine, staying.tenant)


def _mark_deleted(owner_engine: Engine, tenant_id: uuid.UUID) -> None:
    with Session(owner_engine) as owner:
        tenant = owner.get(Tenant, tenant_id)
        assert tenant is not None
        tenant.status = "deleted"
        tenant.deleted_at = datetime.now(timezone.utc)
        owner.add(tenant)
        owner.commit()


def test_a_platform_record_naming_a_member_stops_the_purge_by_name(
    engine: Engine, owner_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A platform-wide row is never deleted to make way for a tenant's purge."""
    monkeypatch.setattr(organization_purge, "get_object_storage", _NoFiles)
    with Session(owner_engine) as owner:
        leaving = _organization(owner, "Publisher")
    publication = uuid.uuid4()
    try:
        with Session(owner_engine) as owner:
            owner.execute(
                text(
                    "INSERT INTO platform_model_publications (id, name, role, state, "
                    "specification, provider_identity, certification, digest, published_by) "
                    "VALUES (:id, 'purge-test', 'entity_encoder', 'available', '{}'::jsonb, "
                    "'{}'::jsonb, '{}'::jsonb, repeat('a', 64), :user)"
                ),
                {"id": publication, "user": leaving.user},
            )
            owner.commit()
        _mark_deleted(owner_engine, leaving.tenant)

        ensure_fixture_reader(owner_engine)
        with principal_scope(FIXTURE_READER), Session(engine) as session:
            with pytest.raises(Exception, match="platform_model_publications"):
                organization_purge.purge_organization(session, leaving.tenant)

        with Session(owner_engine) as owner:
            tenant = owner.get(Tenant, leaving.tenant)
            # Nothing was deleted, and the failed run let go of its claim.
            assert tenant is not None and tenant.purge_claimed_at is None
            assert (
                _count(
                    owner,
                    "SELECT count(*) FROM platform_model_publications WHERE id = :id",
                    id=publication,
                )
                == 1
            )
    finally:
        with Session(owner_engine) as owner:
            owner.execute(
                text("DELETE FROM platform_model_publications WHERE id = :id"),
                {"id": publication},
            )
            owner.commit()
        _remove(owner_engine, leaving.tenant)


def test_purge_functions_refuse_a_tenant_no_purge_has_claimed(
    engine: Engine, owner_engine: Engine
) -> None:
    """Both run as the owner, so they act only on a deleted tenant a purge holds."""
    with Session(owner_engine) as owner:
        live = _organization(owner, "Live")
        unclaimed = _organization(owner, "Unclaimed")
    _mark_deleted(owner_engine, unclaimed.tenant)
    try:
        for org, purge_error in ((live, "not deleted"), (unclaimed, "no purge claim")):
            with Session(engine) as session, pytest.raises(Exception, match="not being purged"):
                session.execute(
                    text("SELECT lodge_tenant_row_counts(:tenant, '{}'::uuid[], '{}'::text[])"),
                    {"tenant": org.tenant},
                )
            with Session(engine) as session, pytest.raises(Exception, match=purge_error):
                session.execute(
                    text("SELECT lodge_purge_tenant_rows(:tenant, '{}'::text[])"),
                    {"tenant": org.tenant},
                )
    finally:
        _remove(owner_engine, live.tenant)
        _remove(owner_engine, unclaimed.tenant)
