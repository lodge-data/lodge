from __future__ import annotations

import base64
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets.avatars import get_avatar
from backend.modules.ontology.hive.evidence import (
    MAX_CROP_BYTES,
    CropEvidence,
    attach_crop_evidence,
)
from backend.modules.ontology.hive.observations import (
    HIVE_OBJECT_TYPE,
    HiveObservation,
    ingest_hive_observations,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("acting_admin", "native_scratch_for_small_tests"),
]

# The magic bytes are what the guard checks, so the fixtures have to carry a
# real JPEG header and trailer rather than arbitrary filler.
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01" + b"\x00" * 64 + b"\xff\xd9"
SECOND_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01" + b"\x11" * 64 + b"\xff\xd9"


def _seed_object(session: Session, project: Project, key: str = "cup-1") -> Entity:
    """Materialize one observed object so there is something to attach to."""

    ingest_hive_observations(
        session,
        project_id=project.id,
        observations=[
            HiveObservation(
                entity_key=key,
                observer="mac-builtin",
                observed_at=datetime.now(timezone.utc),
                object_class="cup",
                x=100.0,
                y=120.0,
                confidence=0.8,
                local_id="1",
                resolution_reason="fixture identity assignment",
                resolution_is_new=True,
                extent_px=100,
            )
        ],
        actor_id=project.owner_id,
    )
    entity = session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.entity_type) == HIVE_OBJECT_TYPE)
        .where(col(Entity.archived_at).is_(None))
    ).first()
    assert entity is not None, "seeding produced no object to attach evidence to"
    return entity


def _crop(data: bytes = JPEG, key: str = "cup-1") -> CropEvidence:
    return CropEvidence(
        entity_key=key,
        observer="mac-builtin",
        local_id="mac-builtin/t/1",
        observed_at=datetime.now(timezone.utc),
        crop_jpeg_b64=base64.b64encode(data).decode("ascii"),
    )


def _media_edges(session: Session, entity: Entity) -> list[AssetEdge]:
    edges = session.exec(select(AssetEdge).where(col(AssetEdge.downstream_id) == entity.id)).all()
    return [
        edge
        for edge in edges
        if (edge.edge_metadata or {}).get("target_locator", {}).get("property") == "media"
    ]


def test_a_crop_lands_in_both_media_and_the_avatar(db_session: Session, project: Project) -> None:
    """The two destinations answer different questions, so both must be written.

    Media is the corpus a judge reasons over; the avatar is the one picture that
    tells a person which object this is. An object with neither is the state the
    ontology was in before this existed: entities nothing can identify.
    """

    entity = _seed_object(db_session, project)

    result = attach_crop_evidence(db_session, project_id=project.id, crops=[_crop()])

    assert result == {"media": 1, "avatars": 1, "skipped": 0}
    assert len(_media_edges(db_session, entity)) == 1
    avatar = get_avatar(
        db_session,
        tenant_id=project.tenant_id,
        asset_kind="entity",
        asset_id=entity.id,
    )
    assert avatar is not None, "the object got no identity picture"


def test_the_avatar_is_set_once_while_every_crop_reaches_media(
    db_session: Session, project: Project
) -> None:
    """An object's identity picture must not flicker frame to frame.

    The detector's preferred crop wanders as confidence moves. If each batch
    reset the avatar, the object's face would change every few seconds while a
    person was looking at it. Media has the opposite requirement: it is the
    evidence trail, so it keeps everything.
    """

    entity = _seed_object(db_session, project)

    attach_crop_evidence(db_session, project_id=project.id, crops=[_crop()])
    first = get_avatar(
        db_session,
        tenant_id=project.tenant_id,
        asset_kind="entity",
        asset_id=entity.id,
    )
    assert first is not None

    second = attach_crop_evidence(db_session, project_id=project.id, crops=[_crop(SECOND_JPEG)])

    # The later crop is evidence, not a new identity.
    assert second["media"] == 1
    assert second["avatars"] == 0
    assert len(_media_edges(db_session, entity)) == 2

    latest = get_avatar(
        db_session,
        tenant_id=project.tenant_id,
        asset_kind="entity",
        asset_id=entity.id,
    )
    assert latest is not None
    assert latest.object_key == first.object_key, "the avatar was overwritten"


def test_redelivered_crop_is_idempotent(db_session: Session, project: Project) -> None:
    entity = _seed_object(db_session, project)
    crop = _crop()

    first = attach_crop_evidence(db_session, project_id=project.id, crops=[crop])
    second = attach_crop_evidence(db_session, project_id=project.id, crops=[crop])

    assert first["media"] == 1
    assert second == {"media": 0, "avatars": 0, "skipped": 0}
    assert len(_media_edges(db_session, entity)) == 1


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (b"<html>not an image", "html masquerading as a crop"),
        (b"", "an empty payload"),
        (b"\xff\xd8" + b"\x00" * (MAX_CROP_BYTES + 1), "a frame rather than a crop"),
    ],
)
def test_payloads_that_are_not_crops_are_refused(
    db_session: Session, project: Project, payload: bytes, reason: str
) -> None:
    """Bytes arriving over MQTT end up behind an <img> tag, so they are checked.

    The broker is reachable by every device on the network. Storing whatever a
    publisher sent would put unvalidated network bytes in front of a browser.
    """

    entity = _seed_object(db_session, project)

    result = attach_crop_evidence(db_session, project_id=project.id, crops=[_crop(payload)])

    assert result == {"media": 0, "avatars": 0, "skipped": 1}, f"stored {reason}"
    assert _media_edges(db_session, entity) == []


def test_a_crop_for_an_unknown_object_is_skipped_not_invented(
    db_session: Session, project: Project
) -> None:
    """A crop can arrive before its entity materializes.

    Creating an entity here would give the same physical object a second
    identity, which is exactly what the resolver exists to prevent. Skipping is
    safe because the next batch carrying this object finds the real one.
    """

    _seed_object(db_session, project)
    before = len(
        db_session.exec(
            select(Entity)
            .where(col(Entity.project_id) == project.id)
            .where(col(Entity.entity_type) == HIVE_OBJECT_TYPE)
        ).all()
    )

    result = attach_crop_evidence(
        db_session, project_id=project.id, crops=[_crop(key="never-seen")]
    )

    assert result == {"media": 0, "avatars": 0, "skipped": 1}
    after = len(
        db_session.exec(
            select(Entity)
            .where(col(Entity.project_id) == project.id)
            .where(col(Entity.entity_type) == HIVE_OBJECT_TYPE)
        ).all()
    )
    assert after == before, "an unknown crop invented a second identity"
