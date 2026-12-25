"""Reviewed identifier output remains exact through real guarded publication."""

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.types import IDENTITY_NAMESPACE_CHANGED_EVENT
from backend.modules.permissions.data_access.admin_writes import authorize_admin_transaction
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.rule_store import RuleConflict, create_rule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.tests.integration.access.test_access_resolution_claim_shadow import _prepare
from backend.tests.integration.access.test_access_resolution_reviews import _approve, _claim, _execute
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.unit.access.test_document_authority_claim_backfill import _namespace


def _setup(engine, f, builder="generic"):
    actor = uuid.UUID(f.principal.principal_id)
    with Session(engine) as session:
        project = session.get(Project, f.project)
        contract_id = _prepare(session, project, builder)
        namespaces = {
            "generic": "orcid",
            "source": "fda_application_number",
            "context": "openalex_author_id",
            "authority": "ror_id",
        }
        namespace = _namespace(session, project, namespaces[builder])
        contract = session.scalar(
            text("SELECT entity_type_name FROM entity_resolution_contracts WHERE id=:id"),
            {"id": contract_id},
        )
        run = EntityResolutionRun(
            tenant_id=f.tenant,
            project_id=f.project,
            contract_id=contract_id,
            contract_version=1,
            entity_type_name=contract,
            status="failed",
        )
        session.add(run)
        session.flush()
        stored = create_rule(
            session,
            f.project,
            Actor(actor, administrator=True),
            name="Identifier classification",
            rule=ClassificationRule.model_validate(
                {
                    "selector": {"asset_kinds": ["entity"]},
                    "scopes": [
                        {
                            "dimension_id": f.dimension,
                            "values": {"source": "identifier", "namespace_id": namespace.id},
                        }
                    ],
                }
            ),
        )
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                "holder_kind,holder_id,may_assign,may_remove) "
                "VALUES(:t,:p,:d,'user',:u,true,true)"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": actor},
        )
        session.commit()
        run_id, rule_id = run.id, stored.id
        entity = session.scalar(
            text("SELECT id FROM entities WHERE project_id=:p"), {"p": f.project}
        )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        authorize_admin_transaction(
            session, f.project, actor, operation="rules", targets=[str(rule_id)]
        )
        review = session.scalar(
            text("SELECT lodge_request_resolution_claim_review(:p,:r,1,:run)"),
            {"p": f.project, "r": rule_id, "run": run_id},
        )
        session.commit()
    return review, rule_id, run_id, entity


@pytest.mark.parametrize(
    "builder,expected",
    [
        ("generic", "0000-0002-1825-0097"),
        ("source", "BLA125469"),
        ("context", "A456"),
        ("authority", "024mw5h28"),
    ],
)
def test_approved_exact_claims_publish_through_current_identifier_guard(
    owner_engine, access_fixture, monkeypatch, builder, expected
):
    from backend.modules.permissions.data_access import resolution_claim_shadow

    f = access_fixture
    review, rule, run, entity = _setup(owner_engine, f, builder)
    result = _execute(owner_engine, _claim(owner_engine, review, "preview"))
    assert result["changes"] == 1
    with Session(owner_engine) as session:
        assert session.scalar(
            text("SELECT count(*) FROM entity_identifier_claims WHERE project_id=:p"),
            {"p": f.project},
        ) == (1 if builder == "authority" else 0)
        proposal = session.scalar(
            text(
                "SELECT after_row FROM lodge_private.resolution_review_changes "
                "WHERE review_id=:id AND target_kind='claim'"
            ),
            {"id": review},
        )
        with pytest.raises(DBAPIError, match="authority"), session.begin_nested():
            session.execute(
                text(
                    "INSERT INTO entity_identifier_claims SELECT * FROM "
                    "jsonb_populate_record(NULL::entity_identifier_claims,CAST(:claim AS jsonb))"
                ),
                {"claim": json.dumps(proposal)},
            )
    item = _approve(owner_engine, f, rule, review)
    monkeypatch.setattr(
        resolution_claim_shadow,
        "run_builders",
        lambda *_args, **_kwargs: pytest.fail("Approved output must never be rederived"),
    )
    assert _execute(owner_engine, item)["applied"]
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT normalized_value FROM entity_identifier_claims "
                    "WHERE project_id=:p AND id=CAST(:claim AS uuid)"
                ),
                {"p": f.project, "claim": proposal["id"]},
            )
            == expected
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM domain_events WHERE project_id=:p AND verb=:verb"),
                {"p": f.project, "verb": IDENTITY_NAMESPACE_CHANGED_EVENT},
            )
            == 1
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM lodge_private.access_record_holds WHERE project_id=:p"),
                {"p": f.project},
            )
            > 0
        )


@pytest.mark.parametrize("change", ["source", "contract", "authority", "cancel", "run"])
def test_changed_source_or_admission_refuses_claim_publication(
    owner_engine, access_fixture, change
):
    f = access_fixture
    review, rule, run, entity = _setup(owner_engine, f)
    _execute(owner_engine, _claim(owner_engine, review, "preview"))
    item = _approve(owner_engine, f, rule, review)
    with owner_engine.begin() as connection:
        if change == "source":
            connection.execute(
                text("UPDATE entities SET canonical_name='Changed evidence' WHERE id=:id"),
                {"id": entity},
            )
        elif change == "contract":
            connection.execute(
                text(
                    "UPDATE entity_resolution_contracts SET version=version+1 "
                    "WHERE id=(SELECT contract_id FROM entity_resolution_runs WHERE id=:id)"
                ),
                {"id": run},
            )
        elif change == "authority":
            connection.execute(
                text("DELETE FROM access_key_authorities WHERE project_id=:p"), {"p": f.project}
            )
        elif change == "run":
            connection.execute(
                text("UPDATE entity_resolution_runs SET status='running' WHERE id=:id"), {"id": run}
            )
        else:
            connection.execute(
                text("UPDATE access_work SET status='cancelling' WHERE id=:id"), {"id": item.id}
            )
    with pytest.raises((RuleConflict, PermissionError, RuntimeError)):
        _execute(owner_engine, item)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM entity_identifier_claims WHERE project_id=:p"),
                {"p": f.project},
            )
            == 0
        )


def test_mid_publication_cancel_rolls_back_claims_and_events(
    owner_engine, access_fixture, monkeypatch
):
    from backend.modules.permissions.data_access import resolution_claim_review
    from backend.modules.permissions.data_access.resolution_review_work import ReviewCancelled

    f = access_fixture
    review, rule, _, _ = _setup(owner_engine, f)
    _execute(owner_engine, _claim(owner_engine, review, "preview"))
    item = _approve(owner_engine, f, rule, review)
    original = resolution_claim_review._apply_page

    def cancel_after_write(session, *args):
        original(session, *args)
        with owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE access_work SET status='cancelling' WHERE id=:id"), {"id": item.id}
            )

    monkeypatch.setattr(resolution_claim_review, "_apply_page", cancel_after_write)
    with pytest.raises(ReviewCancelled):
        _execute(owner_engine, item)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM entity_identifier_claims WHERE project_id=:p"),
                {"p": f.project},
            )
            == 0
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM domain_events WHERE project_id=:p AND verb=:verb"),
                {"p": f.project, "verb": IDENTITY_NAMESPACE_CHANGED_EVENT},
            )
            == 0
        )


def test_failed_private_proposal_commit_cannot_be_approved(
    owner_engine, access_fixture, monkeypatch
):
    from backend.modules.permissions.data_access import resolution_claim_review

    f = access_fixture
    review, rule, _, _ = _setup(owner_engine, f)
    item = _claim(owner_engine, review, "preview")
    original = resolution_claim_review._store

    def failed_store(monitor, table, *args):
        original(monitor, table, *args)
        if table == "resolution_review_changes":
            with Session(owner_engine) as private:
                private.execute(
                    text("CREATE TEMP TABLE failed_parent(id integer PRIMARY KEY) ON COMMIT DROP")
                )
                private.execute(
                    text(
                        "CREATE TEMP TABLE failed_child(id integer REFERENCES failed_parent(id) "
                        "DEFERRABLE INITIALLY DEFERRED) ON COMMIT DROP"
                    )
                )
                private.execute(text("INSERT INTO failed_child VALUES(1)"))
                private.commit()

    monkeypatch.setattr(resolution_claim_review, "_store", failed_store)
    with pytest.raises(DBAPIError):
        _execute(owner_engine, item)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT preview_completed_at FROM lodge_private.resolution_input_reviews "
                    "WHERE id=:id"
                ),
                {"id": review},
            )
            is None
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM entity_identifier_claims WHERE project_id=:p"),
                {"p": f.project},
            )
            == 0
        )
    with pytest.raises(DBAPIError, match="completed current source"):
        _approve(owner_engine, f, rule, review)
