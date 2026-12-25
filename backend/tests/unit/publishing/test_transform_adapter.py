"""Tests for :class:`TransformPublishAdapter`.

Mirrors the network / document_workspace
adapter tests. Pins both halves of the contract every adapter must
satisfy:

- live-state path: payload reflects current row, including run +
  version provenance (``last_run_at``, ``version`` counter, output
  pointer)
- version-pinned path: ``source_version_id`` rebuilds the authored
  fields from a stored ``AssetVersion`` snapshot, with kind+asset_id
  validation that prevents project A from pinning project B's version
  row
- service integration: ``publish()`` end-to-end honors
  ``source_version_id`` and the registered recorder, so the resulting
  ``PublishedDataset`` row carries ``pinned_asset_version_id``

Without an explicit test, a future refactor that drops the
``project_id`` filter on the transform lookup, or a switch to a
weaker version validation, would silently let one project freeze
another project's transform into a publication visible inside the
requesting project.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.core.publishing.service import publish
from backend.core.publishing.transform import TransformPublishAdapter
from backend.models.access.users import User
from backend.models.assets.versions import AssetVersion
from backend.models.projects.projects import Project
from backend.models.transforms import Transform, TransformKind
from backend.modules.assets import AssetKind
from backend.modules.versions import snapshot_transform
from backend.tests.unit.publishing.fixture_provenance import record_fixture_edit

pytestmark = pytest.mark.integration


def _seed_transform(
    session: Session,
    project: Project,
    *,
    display_name: str = "Transform A",
    kind: str = TransformKind.SQL.value,
    source_code: str = "SELECT 1",
    inputs: list[dict] | None = None,
    schedule_cron: str | None = None,
) -> Transform:
    transform = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=display_name,
        description="seeded for adapter test",
        kind=kind,
        source_code=source_code,
        inputs=inputs or [],
        schedule_cron=schedule_cron,
    )
    session.add(transform)
    session.flush()
    return transform


def _record_transform_edit(session: Session, project: Project, transform: Transform) -> None:
    record_fixture_edit(
        session,
        asset_kind=AssetKind.TRANSFORM,
        asset_id=transform.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )


# ---------------------------------------------------------------------------
# Live path
# ---------------------------------------------------------------------------


def test_build_snapshot_happy_path(db_session: Session, project: Project) -> None:
    transform = _seed_transform(
        db_session,
        project,
        display_name="Daily summary",
        kind=TransformKind.SQL.value,
        source_code="SELECT date_trunc('day', ts) AS day FROM events",
        inputs=[{"kind": "datatable", "id": str(uuid.uuid4())}],
        schedule_cron="0 4 * * *",
    )
    transform.last_run_at = datetime(2026, 4, 30, 4, 0, tzinfo=timezone.utc)
    transform.output_asset_kind = "datatable"
    transform.output_asset_id = uuid.uuid4()
    db_session.flush()

    adapter = TransformPublishAdapter()
    payload, source_name = adapter.build_snapshot(
        db_session,
        transform.id,
        project_id=project.id,
    )

    assert source_name == "Daily summary"
    assert payload["schema_version"] == 1
    assert payload["source_type"] == "transform"
    assert payload["transform_id"] == str(transform.id)
    assert payload["project_id"] == str(project.id)
    assert payload["display_name"] == "Daily summary"
    assert payload["kind"] == "sql"
    assert payload["source_code"] == "SELECT date_trunc('day', ts) AS day FROM events"
    assert payload["inputs"] == transform.inputs
    assert payload["schedule_cron"] == "0 4 * * *"
    assert payload["auto_rerun_on_upstream"] is False
    # Provenance — what the transform adapter calls out specifically.
    assert payload["output"]["asset_kind"] == "datatable"
    assert payload["output"]["asset_id"] == str(transform.output_asset_id)
    assert payload["run"]["last_run_at"] == "2026-04-30T04:00:00+00:00"
    assert payload["version"] == 1
    assert payload["version_pin"] is None


def test_build_snapshot_missing_transform_raises(db_session: Session, project: Project) -> None:
    adapter = TransformPublishAdapter()
    with pytest.raises(LookupError) as exc:
        adapter.build_snapshot(
            db_session,
            uuid.uuid4(),
            project_id=project.id,
        )
    assert "not found" in str(exc.value).lower()


def test_build_snapshot_cross_project_raises(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """Transform exists, but ``project_id`` argument names a different
    project — must reject. Without this, project A could freeze
    project B's transform into a publication recorded under project A."""
    other = Project(
        id=uuid.uuid4(),
        name="Other project",
        description=None,
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.flush()
    transform_b = _seed_transform(db_session, other, display_name="B's transform")

    adapter = TransformPublishAdapter()
    with pytest.raises(LookupError):
        adapter.build_snapshot(
            db_session,
            transform_b.id,
            project_id=project.id,
        )


def test_build_snapshot_handles_no_run_yet(db_session: Session, project: Project) -> None:
    """A transform that's never been run still publishes — the
    provenance fields just go to None. Operators should be able to
    cite the recipe before the first run as part of a study
    pre-registration."""
    transform = _seed_transform(db_session, project)
    adapter = TransformPublishAdapter()
    payload, _ = adapter.build_snapshot(
        db_session,
        transform.id,
        project_id=project.id,
    )
    assert payload["run"]["last_run_at"] is None
    assert payload["output"]["asset_kind"] is None
    assert payload["output"]["asset_id"] is None


# ---------------------------------------------------------------------------
# Version-pinned path
# ---------------------------------------------------------------------------


def test_build_snapshot_from_version_id_uses_frozen_state(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The freeze guarantee for transforms: a publication pinned to an
    old version must reflect the AUTHORED state at snapshot time, not
    later edits to source_code/display_name/inputs/schedule.

    Run/version provenance still reflects live state by design — the
    citation should point at the most-recent successful run for the
    recipe, which is stored on the live row."""
    pinned_input = {"kind": "datatable", "id": str(uuid.uuid4())}
    transform = _seed_transform(
        db_session,
        project,
        display_name="Original",
        source_code="SELECT 1",
        inputs=[pinned_input],
        schedule_cron="0 4 * * *",
    )
    _record_transform_edit(db_session, project, transform)
    transform.auto_rerun_on_upstream = True
    db_session.flush()
    version = snapshot_transform(db_session, transform.id, label="v1", actor_id=admin_user.id)

    # Mutate every authored field AFTER the snapshot.
    _record_transform_edit(db_session, project, transform)
    transform.display_name = "Renamed"
    transform.source_code = "SELECT 2"
    transform.schedule_cron = None  # unscheduled
    transform.inputs = []  # cleared
    transform.auto_rerun_on_upstream = False
    transform.last_run_at = datetime(2026, 4, 30, tzinfo=timezone.utc)
    db_session.flush()

    adapter = TransformPublishAdapter()
    payload, source_name = adapter.build_snapshot(
        db_session,
        transform.id,
        project_id=project.id,
        source_version_id=version.id,
    )

    # Authored fields = frozen state.
    assert source_name == "Original"
    assert payload["display_name"] == "Original"
    assert payload["source_code"] == "SELECT 1"
    assert payload["schedule_cron"] == "0 4 * * *"
    # Inputs + auto_rerun were mutated to empty/false on the live row;
    # the pinned payload must still carry the snapshotted values.
    assert payload["inputs"] == [pinned_input]
    assert payload["auto_rerun_on_upstream"] is True

    # Provenance = live state (intentional — citation points at the
    # most-recent run for this recipe).
    assert payload["run"]["last_run_at"] == "2026-04-30T00:00:00+00:00"

    # Pin metadata recorded.
    pin = payload["version_pin"]
    assert pin is not None
    assert pin["asset_version_id"] == str(version.id)
    assert pin["version_number"] == version.version_number
    assert pin["label"] == "v1"


def test_build_snapshot_rejects_unknown_version_id(db_session: Session, project: Project) -> None:
    transform = _seed_transform(db_session, project)
    adapter = TransformPublishAdapter()
    with pytest.raises(LookupError) as exc:
        adapter.build_snapshot(
            db_session,
            transform.id,
            project_id=project.id,
            source_version_id=uuid.uuid4(),
        )
    assert "not found" in str(exc.value).lower()


def test_build_snapshot_rejects_version_for_different_transform(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """A version belongs to one transform. Trying to publish transform
    A using transform B's version row would silently let A inherit
    B's source_code. Reject."""
    transform_a = _seed_transform(db_session, project, display_name="A")
    transform_b = _seed_transform(db_session, project, display_name="B")
    version_b = snapshot_transform(db_session, transform_b.id, label="b-v1", actor_id=admin_user.id)

    adapter = TransformPublishAdapter()
    with pytest.raises(LookupError) as exc:
        adapter.build_snapshot(
            db_session,
            transform_a.id,
            project_id=project.id,
            source_version_id=version_b.id,
        )
    assert "belongs to transform" in str(exc.value)


# ---------------------------------------------------------------------------
# Service integration
# ---------------------------------------------------------------------------


def test_publish_creates_row_with_pinned_recorder_version(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """End-to-end: the publish service runs the registered recorder
    on the live path, so the resulting ``PublishedDataset`` row has
    ``pinned_asset_version_id`` set to a fresh AssetVersion."""
    transform = _seed_transform(db_session, project)
    pub = publish(
        db_session,
        project_id=project.id,
        source_type="transform",
        source_id=transform.id,
        user_id=admin_user.id,
        visibility="org",
        label="First publish",
    )
    db_session.commit()

    assert pub.source_type == "transform"
    assert pub.source_name_at_publish == "Transform A"
    assert pub.pinned_asset_version_id is not None
    assert pub.pinned_asset_kind == "transform"
    assert pub.payload["source_code"] == "SELECT 1"
    assert pub.payload["version_pin"] is None  # adapter only emits this on the pinned path
    # Confirm the pinned version row actually points back at this
    # transform — without this cross-check, a future regression in
    # snapshot_transform that wrote the wrong asset_id would still
    # leave the publication looking pinned.
    pinned_version = db_session.get(AssetVersion, pub.pinned_asset_version_id)
    assert pinned_version is not None
    assert pinned_version.asset_id == transform.id
    assert pinned_version.asset_kind == "transform"


def test_publish_with_source_version_id_uses_frozen_state(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """Pinning an existing AssetVersion at publish time keeps the
    authored fields frozen even after subsequent live edits."""
    transform = _seed_transform(db_session, project, display_name="V1", source_code="SELECT 1")
    version = snapshot_transform(db_session, transform.id, label="snap", actor_id=admin_user.id)

    _record_transform_edit(db_session, project, transform)
    transform.source_code = "SELECT 2"
    transform.display_name = "V1 (renamed)"
    db_session.flush()

    pub = publish(
        db_session,
        project_id=project.id,
        source_type="transform",
        source_id=transform.id,
        user_id=admin_user.id,
        visibility="org",
        label="Pinned publish",
        source_version_id=version.id,
    )
    db_session.commit()

    assert pub.pinned_asset_version_id == version.id
    assert pub.payload["display_name"] == "V1"
    assert pub.payload["source_code"] == "SELECT 1"
    assert pub.source_name_at_publish == "V1"
