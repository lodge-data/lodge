"""Unit tests for the asset-version storage service."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.versions import AssetVersion
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.versions import (
    AssetVersionNotFoundError,
    count_versions,
    create_version,
    get_version,
    get_version_by_number,
    latest_version,
    list_versions,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _version_test_project(db_session: Session, project: Project):
    db_session.info["version_test_project"] = project


def _table_id(session: Session) -> uuid.UUID:
    project = session.info["version_test_project"]
    table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Version source",
        pg_table_name="version_" + uuid.uuid4().hex,
    )
    session.add(table)
    session.flush()
    return table.id


def _document_id(
    session: Session, *, tenant_id: uuid.UUID | None = None, asset_id: uuid.UUID | None = None
) -> uuid.UUID:
    document = Document(
        id=asset_id or uuid.uuid4(),
        title="Version source",
        source_path="version-source.txt",
        tenant_id=tenant_id,
    )
    session.add(document)
    session.flush()
    return document.id


def _snapshot(**fields) -> dict:
    return {"name": "hello", "payload": {"k": "v"}, **fields}


class TestCreateVersion:
    def test_first_write_assigns_version_1(self, db_session: Session, admin_user: User) -> None:
        asset_id = _table_id(db_session)
        row = create_version(
            db_session,
            AssetKind.DATATABLE,
            asset_id,
            _snapshot(),
            actor_id=admin_user.id,
        )
        db_session.commit()
        assert row.version_number == 1
        assert row.asset_kind == "datatable"
        assert row.asset_id == asset_id
        assert row.created_by == admin_user.id
        assert row.snapshot["name"] == "hello"

    def test_sequential_writes_increment(self, db_session: Session, admin_user: User) -> None:
        asset_id = _table_id(db_session)
        r1 = create_version(db_session, AssetKind.DATATABLE, asset_id, _snapshot(v=1))
        r2 = create_version(db_session, AssetKind.DATATABLE, asset_id, _snapshot(v=2))
        r3 = create_version(db_session, AssetKind.DATATABLE, asset_id, _snapshot(v=3))
        db_session.commit()
        assert [r1.version_number, r2.version_number, r3.version_number] == [1, 2, 3]

    def test_different_assets_get_independent_counters(self, db_session: Session) -> None:
        a1 = _table_id(db_session)
        a2 = _table_id(db_session)
        create_version(db_session, AssetKind.DATATABLE, a1, _snapshot())
        create_version(db_session, AssetKind.DATATABLE, a1, _snapshot())
        create_version(db_session, AssetKind.DATATABLE, a2, _snapshot())
        db_session.commit()
        a1_latest = latest_version(db_session, AssetKind.DATATABLE, a1)
        a2_latest = latest_version(db_session, AssetKind.DATATABLE, a2)
        assert a1_latest.version_number == 2
        assert a2_latest.version_number == 1

    def test_same_asset_id_different_kind_independent(self, db_session: Session) -> None:
        # Same UUID used across two kinds (UUID4 collision would
        # be absurd in practice but the version-number allocation
        # must still scope per-kind — otherwise a UUID4 collision
        # between a datatable and a document would silently share
        # a counter).
        asset_id = _table_id(db_session)
        _document_id(db_session, asset_id=asset_id)
        create_version(db_session, AssetKind.DATATABLE, asset_id, _snapshot())
        create_version(db_session, AssetKind.DOCUMENT, asset_id, _snapshot())
        db_session.commit()
        assert latest_version(db_session, AssetKind.DATATABLE, asset_id).version_number == 1
        assert latest_version(db_session, AssetKind.DOCUMENT, asset_id).version_number == 1

    def test_label_stored_and_stripped(self, db_session: Session) -> None:
        asset_id = _table_id(db_session)
        row = create_version(
            db_session,
            AssetKind.DATATABLE,
            asset_id,
            _snapshot(),
            label="  pre-review  ",
        )
        db_session.commit()
        assert row.label == "pre-review"

    def test_label_coerced_to_none_when_whitespace_only(self, db_session: Session) -> None:
        asset_id = _table_id(db_session)
        row = create_version(
            db_session,
            AssetKind.DATATABLE,
            asset_id,
            _snapshot(),
            label="   ",
        )
        db_session.commit()
        assert row.label is None

    def test_enum_string_form_accepted(self, db_session: Session) -> None:
        # Callers can pass the raw string (decoded from an API
        # payload) without converting.
        asset_id = _table_id(db_session)
        row = create_version(db_session, "datatable", asset_id, _snapshot())
        db_session.commit()
        assert row.asset_kind == "datatable"

    def test_unknown_kind_rejected(self, db_session: Session) -> None:
        with pytest.raises(ValueError):
            create_version(db_session, "not_a_real_kind", uuid.uuid4(), _snapshot())

    def test_non_json_serializable_snapshot_fails_fast(self, db_session: Session) -> None:
        # A datetime / Decimal / UUID in the snapshot dict would
        # otherwise slip past create_version and explode at
        # commit time with a confusing DataError. Fail fast at
        # the API boundary instead so the caller sees a clear
        # ValueError tied to their own stack.
        from datetime import datetime

        with pytest.raises(ValueError, match="not JSON-serializable"):
            create_version(
                db_session,
                AssetKind.DATATABLE,
                uuid.uuid4(),
                {"taken_at": datetime.now()},  # datetime, not a string
            )


class TestListAndCount:
    def test_list_newest_first(self, db_session: Session) -> None:
        asset_id = _table_id(db_session)
        for i in range(3):
            create_version(db_session, AssetKind.DATATABLE, asset_id, _snapshot(v=i))
        db_session.commit()
        rows = list_versions(db_session, AssetKind.DATATABLE, asset_id)
        assert [r.version_number for r in rows] == [3, 2, 1]

    def test_count_matches(self, db_session: Session) -> None:
        asset_id = _table_id(db_session)
        for _ in range(5):
            create_version(db_session, AssetKind.DATATABLE, asset_id, _snapshot())
        db_session.commit()
        assert count_versions(db_session, AssetKind.DATATABLE, asset_id) == 5

    def test_pagination_via_limit_offset(self, db_session: Session) -> None:
        asset_id = _table_id(db_session)
        for i in range(10):
            create_version(db_session, AssetKind.DATATABLE, asset_id, _snapshot(v=i))
        db_session.commit()
        first_page = list_versions(db_session, AssetKind.DATATABLE, asset_id, limit=3, offset=0)
        second_page = list_versions(db_session, AssetKind.DATATABLE, asset_id, limit=3, offset=3)
        assert [r.version_number for r in first_page] == [10, 9, 8]
        assert [r.version_number for r in second_page] == [7, 6, 5]


class TestGetByKey:
    def test_get_missing_raises(self, db_session: Session) -> None:
        with pytest.raises(AssetVersionNotFoundError):
            get_version(db_session, uuid.uuid4())

    def test_get_by_number_missing_raises(self, db_session: Session) -> None:
        with pytest.raises(AssetVersionNotFoundError):
            get_version_by_number(db_session, AssetKind.DATATABLE, uuid.uuid4(), 1)

    def test_get_by_number_round_trips(self, db_session: Session) -> None:
        asset_id = _table_id(db_session)
        create_version(db_session, AssetKind.DATATABLE, asset_id, _snapshot())
        v2 = create_version(db_session, AssetKind.DATATABLE, asset_id, _snapshot(), label="v2")
        db_session.commit()
        got = get_version_by_number(db_session, AssetKind.DATATABLE, asset_id, 2)
        assert got.id == v2.id
        assert got.label == "v2"

    def test_latest_returns_none_for_unversioned_asset(self, db_session: Session) -> None:
        assert latest_version(db_session, AssetKind.DATATABLE, uuid.uuid4()) is None


class TestWriteOnceInvariant:
    def test_unique_constraint_on_kind_id_version(self, db_session: Session) -> None:
        # Direct INSERT of a duplicate (kind, id, version) must be
        # rejected by the unique constraint — guarding against a
        # buggy future caller that tries to bypass create_version.
        from sqlalchemy.exc import IntegrityError

        asset_id = _table_id(db_session)
        create_version(db_session, AssetKind.DATATABLE, asset_id, _snapshot())
        db_session.commit()
        with pytest.raises(IntegrityError):
            duplicate = AssetVersion(
                asset_kind="datatable",
                asset_id=asset_id,
                version_number=1,
                snapshot={},
            )
            db_session.add(duplicate)
            db_session.commit()
        db_session.rollback()


class TestCreateVersionTenantStamping:
    """Pin: ``create_version`` fills ``tenant_id`` from request
    context when the caller didn't set one. Caller-supplied
    tenant_id wins. Outside a request, NULL is preserved."""

    def test_auto_stamps_from_context(self, db_session: Session) -> None:
        from backend.core.middleware.tenant_context import _current_tenant_id

        active = uuid.uuid4()
        token = _current_tenant_id.set(active)
        try:
            v = create_version(
                db_session,
                AssetKind.DOCUMENT,
                _document_id(db_session, tenant_id=active),
                _snapshot(),
            )
            assert v.tenant_id == active
        finally:
            _current_tenant_id.reset(token)

    def test_explicit_tenant_id_preserved(self, db_session: Session) -> None:
        from backend.core.middleware.tenant_context import _current_tenant_id

        explicit = uuid.uuid4()
        document_id = _document_id(db_session, tenant_id=explicit)
        v = create_version(
            db_session,
            AssetKind.DOCUMENT,
            document_id,
            _snapshot(),
            tenant_id=explicit,
        )
        assert v.tenant_id == explicit

        # Under another tenant's scope the explicit value is still not
        # rebound; row security refuses the cross-tenant write instead.
        token = _current_tenant_id.set(uuid.uuid4())
        try:
            with pytest.raises(DBAPIError, match="row-level security"):
                with db_session.begin_nested():
                    create_version(
                        db_session,
                        AssetKind.DOCUMENT,
                        document_id,
                        _snapshot(),
                        tenant_id=explicit,
                    )
                    db_session.flush()
        finally:
            _current_tenant_id.reset(token)

    def test_no_context_keeps_null(self, db_session: Session) -> None:
        v = create_version(
            db_session,
            AssetKind.DOCUMENT,
            _document_id(db_session),
            _snapshot(),
        )
        assert v.tenant_id is None

    def test_no_context_stamps_from_asset(self, db_session: Session, admin_user: User) -> None:
        tenant_id = uuid.uuid4()
        project = Project(
            id=uuid.uuid4(),
            name="Version tenant",
            tenant_id=tenant_id,
            owner_id=admin_user.id,
        )
        db_session.add(project)
        db_session.flush()
        table = DataTable(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            project_id=project.id,
            display_name="Versioned table",
            pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
            source_filename="table.csv",
        )
        db_session.add(table)
        db_session.commit()

        v = create_version(
            db_session,
            AssetKind.DATATABLE,
            table.id,
            _snapshot(),
        )

        assert v.tenant_id == tenant_id

    def test_explicit_tenant_must_match_asset(self, db_session: Session, admin_user: User) -> None:
        tenant_id = uuid.uuid4()
        project = Project(
            id=uuid.uuid4(),
            name="Version tenant",
            tenant_id=tenant_id,
            owner_id=admin_user.id,
        )
        db_session.add(project)
        db_session.flush()
        table = DataTable(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            project_id=project.id,
            display_name="Versioned table",
            pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
            source_filename="table.csv",
        )
        db_session.add(table)
        db_session.commit()

        with pytest.raises(ValueError, match="tenant_id does not match asset"):
            create_version(
                db_session,
                AssetKind.DATATABLE,
                table.id,
                _snapshot(),
                tenant_id=uuid.uuid4(),
            )
