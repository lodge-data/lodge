"""An embed token's reader reads the one project of its publication and nothing else."""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from backend.models.knowledge.entities import Entity
from backend.modules.embeds import EmbedRedeemError, embed_reader_scope
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID
from backend.tests.integration.apps.asset_embeds_helpers import *  # noqa: F403


def _entity(db_session: Session, project: Project, name: str) -> None:
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=name,
            mention_count=1,
        )
    )
    db_session.commit()


def _second_project(db_session: Session, owner: User) -> Project:
    other = Project(
        id=uuid.uuid4(), tenant_id=DEFAULT_TEST_TENANT_ID, name="Other", owner_id=owner.id
    )
    db_session.add(other)
    db_session.commit()
    return other


def _names(db_session: Session) -> set[str]:
    return {row[0] for row in db_session.execute(text("SELECT canonical_name FROM entities"))}


def test_the_token_records_the_project_of_its_publication(
    db_session: Session, project: Project, admin_user: User
) -> None:
    pub = _seed_publication(db_session, project)
    issued = issue_embed_token(
        db_session, asset_kind="published_dataset", asset_id=pub.id, created_by=admin_user.id
    )
    db_session.commit()
    assert db_session.get(AssetEmbedToken, issued.id).project_id == project.id


def test_an_embed_reader_does_not_see_a_second_projects_rows(
    db_session: Session, project: Project, admin_user: User
) -> None:
    other = _second_project(db_session, admin_user)
    _entity(db_session, project, "Embedded project row")
    _entity(db_session, other, "Second project row")
    pub = _seed_publication(db_session, project)
    issued = issue_embed_token(
        db_session, asset_kind="published_dataset", asset_id=pub.id, created_by=admin_user.id
    )
    db_session.commit()
    assert {"Embedded project row", "Second project row"} <= _names(db_session)
    with embed_reader_scope(db_session, plaintext=issued.plaintext):
        assert _names(db_session) == {"Embedded project row"}


def test_a_token_with_no_recorded_project_reads_nothing(
    db_session: Session, project: Project, admin_user: User
) -> None:
    pub = _seed_publication(db_session, project)
    issued = issue_embed_token(
        db_session, asset_kind="published_dataset", asset_id=pub.id, created_by=admin_user.id
    )
    db_session.execute(
        text("UPDATE asset_embed_tokens SET project_id = NULL WHERE id = :i"), {"i": issued.id}
    )
    db_session.commit()
    with pytest.raises(EmbedRedeemError):
        with embed_reader_scope(db_session, plaintext=issued.plaintext):
            pass
