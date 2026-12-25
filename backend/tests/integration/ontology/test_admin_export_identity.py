"""Identity history is complete in a tenant's signed portability export."""

import importlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionElection,
)
from backend.tests.integration.apps.test_admin_export_receiver import _bundle

pytest_plugins = [
    "backend.tests.integration.apps.test_admin_export_receiver",
    "backend.tests.support.data_access",
]


def test_identity_export_manifest_upgrade_and_downgrade(owner_engine):
    migration = importlib.import_module("backend.migrations.versions.0825_admin_export_identity")
    expected = json.loads(
        (Path(__file__).parents[3] / "migrations/sql/0738_admin_export_manifest.json").read_text()
    )
    query = text("SELECT * FROM lodge_private.admin_export_manifest ORDER BY mode DESC, position")
    with owner_engine.connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                migration.downgrade()
                old = [dict(row) for row in connection.execute(query).mappings()]
                assert not any(x["label"] == "entity_graph_revision_elections" for x in old)
                migration.upgrade()
                current = [dict(row) for row in connection.execute(query).mappings()]
                assert current == expected
                migration.upgrade()
                assert [dict(row) for row in connection.execute(query).mappings()] == current
                migration.downgrade()
                assert [dict(row) for row in connection.execute(query).mappings()] == old
        finally:
            transaction.rollback()


def test_tenant_export_includes_identity_history(
    owner_engine, engine, access_fixture, export_people
):
    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            tenant_id=f.tenant,
            project_id=f.project,
            entity_type="record",
            canonical_name="Archived identity",
            archived_at=datetime.now(timezone.utc),
            archived_reason="merge",
            fold_provenance={"evidence": "complete"},
        )
        revision = EntityGraphRevision(tenant_id=f.tenant, project_id=f.project, revision_number=1)
        session.add_all([entity, revision])
        session.flush()
        election = EntityGraphRevisionElection(
            tenant_id=f.tenant,
            revision_id=revision.id,
            survivor_entity_id=entity.id,
            reason="ranked",
        )
        other_tenant_election = EntityGraphRevisionElection(
            tenant_id=uuid.uuid4(),
            revision_id=revision.id,
            survivor_entity_id=uuid.uuid4(),
            reason="ranked",
        )
        session.add_all([election, other_tenant_election])
        session.commit()
        entity_id, election_id = str(entity.id), str(election.id)
        other_tenant_election_id = str(other_tenant_election.id)

    bundle = _bundle(engine, export_people.operator, None, "tenant", f.tenant)
    entities = {row["id"]: row for row in bundle.sections["entities"]["rows"]}
    assert entities[entity_id]["archived_reason"] == "merge"
    assert entities[entity_id]["fold_provenance"] == {"evidence": "complete"}
    elections = {
        row["id"]: row for row in bundle.sections["entity_graph_revision_elections"]["rows"]
    }
    assert elections[election_id]["survivor_entity_id"] == entity_id
    assert other_tenant_election_id not in elections
