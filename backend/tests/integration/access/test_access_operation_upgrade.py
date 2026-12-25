"""Existing classification holds remain releasable after operation migration."""

from alembic import command
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.tests.integration.access.test_access_classification_admission import (
    _field_rule,
    _grant,
)
from backend.tests.integration.access.test_access_rules_engine import (
    _review_rule_inputs,
    _run,
    _visible,
)
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import (
    at_access_revision,
    insert_at_revision,
    resolvers_before_the_tenant_vocabulary,
)
from backend.tests.support.historical_access import migration_config as _migration_config


@at_access_revision("0698")
def test_existing_anonymous_hold_becomes_a_reviewable_rule_hold(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    config = _migration_config(owner_engine)
    try:
        with resolvers_before_the_tenant_vocabulary(owner_engine), Session(owner_engine) as session:
            stored = _field_rule(session, f)
            record = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="person",
                canonical_name="Person",
                properties={"team": "first"},
            )
            insert_at_revision(session, record)
            identifier = record.id
            assert (
                session.scalar(
                    text(
                        "SELECT count(*) FROM lodge_private.access_record_holds "
                        "WHERE project_id=:p AND target_id=:id"
                    ),
                    {"p": f.project, "id": identifier},
                )
                == 1
            )
            session.commit()
    finally:
        command.upgrade(config, "head")
    with Session(owner_engine) as session:
        holds = session.execute(
            text(
                "SELECT rule_id,instance_id,source_kind FROM lodge_private.access_record_holds "
                "WHERE project_id=:p AND target_id=:id"
            ),
            {"p": f.project, "id": identifier},
        ).all()
        assert holds == [(stored.id, identifier, "rule")]
        assert (
            session.scalar(
                text("SELECT applied_version FROM access_rules WHERE id=:r"), {"r": stored.id}
            )
            == 0
        )
        _review_rule_inputs(session, f, stored.id)
        _grant(session, f, f.first)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM lodge_private.access_record_holds WHERE project_id=:p"),
                {"p": f.project},
            )
            == 0
        )
