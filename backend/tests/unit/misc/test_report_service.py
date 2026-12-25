"""Unit tests for the report-builder service layer.

Covers model validators, CRUD helpers, asset-ref validation, and
optimistic concurrency. The endpoint-layer tests live in
``backend/tests/api/misc/test_reports.py``.
"""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.documents.reports import (
    AssetRef,
    ReportCreate,
    ReportUpdate,
)
from backend.models.projects.projects import Project
from backend.modules.reports import (
    InvalidAssetRefError,
    ReportNotFoundError,
    ReportVersionConflictError,
    create_report,
    delete_report,
    get_report,
    list_reports,
    update_report,
    validate_asset_refs,
)

pytestmark = pytest.mark.unit


def _seed_project(db_session: Session, owner: User, name: str = "Report Test") -> Project:
    project = Project(id=uuid.uuid4(), name=name, owner_id=owner.id)
    db_session.add(project)
    db_session.commit()
    db_session.refresh(project)
    return project


def _seed_document(db_session: Session, project: Project) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title="cited.pdf",
        source_path="/tmp/cited.pdf",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


class TestModelValidators:
    def test_title_required_nonblank(self) -> None:
        with pytest.raises(ValidationError):
            ReportCreate(title="   ")
        with pytest.raises(ValidationError):
            ReportCreate(title="")

    def test_title_stripped(self) -> None:
        rc = ReportCreate(title="  Field Report  ")
        assert rc.title == "Field Report"

    def test_body_size_cap(self) -> None:
        too_big = "x" * 2_000_000
        with pytest.raises(ValidationError):
            ReportCreate(title="ok", body_markdown=too_big)

    def test_body_size_cap_counts_utf8_bytes(self) -> None:
        # A multi-byte character payload should be rejected on
        # byte count, not character count. "🚀" is 4 bytes; a
        # 300_000-rocket string is 1_200_000 bytes > 1 MiB cap
        # but only 300_000 characters (under a naive char-count
        # ceiling of 1M). Must still fail.
        payload = "🚀" * 300_000
        with pytest.raises(ValidationError):
            ReportCreate(title="ok", body_markdown=payload)

    def test_asset_ref_count_cap(self) -> None:
        refs = [{"kind": "document", "id": str(uuid.uuid4())} for _ in range(501)]
        with pytest.raises(ValidationError):
            ReportCreate(title="ok", asset_refs=refs)

    def test_asset_ref_label_stripped(self) -> None:
        ref = AssetRef(kind="document", id=uuid.uuid4(), label="  Fig 2  ")
        assert ref.label == "Fig 2"

    def test_asset_ref_kind_enum_enforced(self) -> None:
        with pytest.raises(ValidationError):
            AssetRef(kind="not_a_real_kind", id=uuid.uuid4())

    def test_update_title_cannot_be_blank(self) -> None:
        with pytest.raises(ValidationError):
            ReportUpdate(title="  ")

    def test_update_rejects_noop(self) -> None:
        # Every content field None and only if_match_version
        # supplied -> 422. A silent version bump on a no-op PUT
        # would break every other writer's optimistic-concurrency
        # check without changing data.
        with pytest.raises(ValidationError):
            ReportUpdate()
        with pytest.raises(ValidationError):
            ReportUpdate(if_match_version=3)

    def test_update_accepts_single_field(self) -> None:
        # At least one of title/body/asset_refs is enough.
        ReportUpdate(title="v2")
        ReportUpdate(body_markdown="...")
        ReportUpdate(asset_refs=[])


class TestValidateAssetRefs:
    def test_empty_is_noop(self, db_session: Session) -> None:
        validate_asset_refs(db_session, uuid.uuid4(), [])

    def test_accepts_in_project_ref(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        doc = _seed_document(db_session, project)
        validate_asset_refs(
            db_session,
            project.id,
            [AssetRef(kind="document", id=doc.id)],
        )

    def test_rejects_nonexistent_ref(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        with pytest.raises(InvalidAssetRefError):
            validate_asset_refs(
                db_session,
                project.id,
                [AssetRef(kind="document", id=uuid.uuid4())],
            )

    def test_rejects_cross_project_ref(self, db_session: Session, admin_user: User) -> None:
        # Asset belongs to project A; ref comes from report in
        # project B. Gate must reject — a report in B would
        # otherwise act as a handle to A's asset.
        project_a = _seed_project(db_session, admin_user, "A")
        project_b = _seed_project(db_session, admin_user, "B")
        doc_in_a = _seed_document(db_session, project_a)
        with pytest.raises(InvalidAssetRefError) as exc:
            validate_asset_refs(
                db_session,
                project_b.id,
                [AssetRef(kind="document", id=doc_in_a.id)],
            )
        # The specific ref that failed is surfaced so the UI can
        # highlight the offending row in a bulk submission.
        assert exc.value.asset_id == doc_in_a.id
        assert exc.value.kind.value == "document"

    def test_mixed_batch_surfaces_deterministic_id(
        self, db_session: Session, admin_user: User
    ) -> None:
        # Two missing ids -> the service must surface the same
        # offending id every call (sorted order) so test
        # assertions + UI retries don't flicker.
        project = _seed_project(db_session, admin_user)
        ids = sorted(
            [
                uuid.UUID("00000000-0000-0000-0000-000000000001"),
                uuid.UUID("00000000-0000-0000-0000-000000000002"),
            ]
        )
        with pytest.raises(InvalidAssetRefError) as exc:
            validate_asset_refs(
                db_session,
                project.id,
                [AssetRef(kind="document", id=i) for i in ids],
            )
        assert exc.value.asset_id == ids[0]


class TestCreateReport:
    def test_round_trip(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        doc = _seed_document(db_session, project)
        report = create_report(
            db_session,
            project.id,
            ReportCreate(
                title="Q1 Findings",
                body_markdown="# Summary\n\nResults were promising.",
                asset_refs=[AssetRef(kind="document", id=doc.id, label="Fig 1")],
            ),
            actor_id=admin_user.id,
        )
        db_session.commit()
        assert report.title == "Q1 Findings"
        assert report.version == 1
        assert report.created_by == admin_user.id
        assert report.asset_refs[0]["id"] == str(doc.id)
        assert report.asset_refs[0]["label"] == "Fig 1"

    def test_bad_ref_rolled_back_cleanly(self, db_session: Session, admin_user: User) -> None:
        # A bad ref raises before the insert lands.
        project = _seed_project(db_session, admin_user)
        with pytest.raises(InvalidAssetRefError):
            create_report(
                db_session,
                project.id,
                ReportCreate(
                    title="Broken",
                    asset_refs=[AssetRef(kind="document", id=uuid.uuid4())],
                ),
                actor_id=admin_user.id,
            )
        # No partial write.
        assert list_reports(db_session, project.id) == []


class TestGetAndList:
    def test_get_missing_raises(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        with pytest.raises(ReportNotFoundError):
            get_report(db_session, project.id, uuid.uuid4())

    def test_get_cross_project_is_not_found(self, db_session: Session, admin_user: User) -> None:
        project_a = _seed_project(db_session, admin_user, "A")
        project_b = _seed_project(db_session, admin_user, "B")
        report = create_report(
            db_session,
            project_a.id,
            ReportCreate(title="A's report"),
            actor_id=admin_user.id,
        )
        db_session.commit()
        # Valid id, wrong project -> 404 path.
        with pytest.raises(ReportNotFoundError):
            get_report(db_session, project_b.id, report.id)

    def test_list_newest_first(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        r1 = create_report(db_session, project.id, ReportCreate(title="first"))
        r2 = create_report(db_session, project.id, ReportCreate(title="second"))
        db_session.commit()
        rows = list_reports(db_session, project.id)
        assert [r.id for r in rows[:2]] == [r2.id, r1.id]


class TestUpdateReport:
    def test_partial_update(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        report = create_report(db_session, project.id, ReportCreate(title="draft"))
        db_session.commit()

        updated = update_report(
            db_session,
            project.id,
            report.id,
            ReportUpdate(body_markdown="# New content"),
            actor_id=admin_user.id,
        )
        db_session.commit()
        assert updated.title == "draft"  # untouched
        assert updated.body_markdown == "# New content"
        assert updated.version == 2
        assert updated.updated_by == admin_user.id

    def test_version_conflict_raises(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        report = create_report(db_session, project.id, ReportCreate(title="draft"))
        db_session.commit()
        # Someone else already bumped to v2.
        update_report(db_session, project.id, report.id, ReportUpdate(title="v2"))
        db_session.commit()
        with pytest.raises(ReportVersionConflictError) as exc:
            update_report(
                db_session,
                project.id,
                report.id,
                ReportUpdate(title="stale", if_match_version=1),
            )
        assert exc.value.current_version == 2

    def test_update_rejects_bad_ref(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        report = create_report(db_session, project.id, ReportCreate(title="ok"))
        db_session.commit()
        with pytest.raises(InvalidAssetRefError):
            update_report(
                db_session,
                project.id,
                report.id,
                ReportUpdate(asset_refs=[AssetRef(kind="document", id=uuid.uuid4())]),
            )

    def test_update_missing_raises(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        with pytest.raises(ReportNotFoundError):
            update_report(db_session, project.id, uuid.uuid4(), ReportUpdate(title="x"))


class TestDeleteReport:
    def test_deletes(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        report = create_report(db_session, project.id, ReportCreate(title="tmp"))
        db_session.commit()
        delete_report(db_session, project.id, report.id)
        db_session.commit()
        with pytest.raises(ReportNotFoundError):
            get_report(db_session, project.id, report.id)

    def test_delete_missing_raises(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        with pytest.raises(ReportNotFoundError):
            delete_report(db_session, project.id, uuid.uuid4())
