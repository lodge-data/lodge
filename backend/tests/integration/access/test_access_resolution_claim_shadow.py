"""Actual claim builders cannot leak writes or events from review previews."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.events.bus import subscription
from backend.modules.permissions.data_access import resolution_claim_shadow as shadow
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import (
    source_entity,
    source_mapping,
)
from backend.tests.unit.access.test_document_authority_claim_backfill import (
    _contract,
    _document,
    _entity,
    _namespace,
)
from backend.tests.unit.ontology.test_document_context_identifier_claims import (
    _openalex_authorship_mappings,
    _run,
)


def _prepare(session, project, builder):
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        strategy="deterministic_only",
        metadata_json={"source_defined": builder != "generic"},
    )
    if builder == "generic":
        session.add(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="person",
                canonical_name="Researcher",
                properties={"orcid": "0000-0002-1825-0097"},
            )
        )
    elif builder == "source":
        table, mapping = source_mapping(
            session,
            project,
            entity_type="regulatory_submission",
            identity_columns=["application_number"],
            identity_resolution={
                "identifier_claims": [
                    {
                        "namespace": "fda_application_number",
                        "column": "application_number",
                        "role": "entity_unique",
                    }
                ]
            },
        )
        contract.entity_type_name = "regulatory_submission"
        entity = source_entity(
            project,
            table_id=table.id,
            name="Submission",
            identity={"application_number": "BLA 125469"},
        )
        run = TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint="test-schema",
            status="completed",
        )
        session.add_all([entity, run])
        session.flush()
        session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=entity.id,
                row_key="row-1",
                source_columns={"application_number": "BLA 125469"},
                identity_values={"application_number": "BLA 125469"},
            )
        )
    elif builder == "context":
        mapping, _, _ = _openalex_authorship_mappings(session, project)
        contract.entity_type_name = "author"
        document = Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="Compiler notes",
            source_path="source:openalex_works:W123.txt",
        )
        author = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="author",
            canonical_name="Ada Lovelace",
            properties={},
            source_asset_kind="document",
            source_asset_id=document.id,
        )
        run = _run(project, mapping)
        session.add_all([document, author, run])
        session.flush()
        session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=mapping.datatable_id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                row_key="authorship-1",
                identity_values={"work_id": "W123", "author_id": "A456"},
                source_columns={"author_name": "Ada Lovelace"},
                source_asset_kind="datatable",
                source_asset_id=mapping.datatable_id,
            )
        )
    else:
        namespace = _namespace(session, project, "ror_id")
        contract = _contract(project, entity_type="institution", namespace="ror_id")
        contract.metadata_json = {"source_defined": True}
        document = _document(session, project)
        authority = _entity(session, project, "institution", "University of Chicago")
        _entity(
            session,
            project,
            "institution",
            " University   of Chicago ",
            source_asset_id=document.id,
        )
        session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=authority.id,
                entity_type_name="institution",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value="https://ror.org/024mw5h28",
                normalized_value="024mw5h28",
                validation_status="valid",
            )
        )
    session.add(contract)
    session.commit()
    return contract.id


def _live(session, project):
    tables = (
        "entity_identifier_claims",
        "entities",
        "documents",
        "domain_events",
        "operational_map_events",
    )
    result = {}
    for table in tables:
        result[table] = session.scalar(
            text(
                "SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text),'[]') "
                f"FROM {table} t WHERE project_id=:p"
            ),
            {"p": project},
        )
    result["namespaces"] = session.scalar(
        text("SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY id),'[]') FROM identity_namespaces t")
    )
    return result


def _preview(session, f, contract, store):
    return shadow.preview_claim_delta(
        session,
        contract,
        project_id=f.project,
        tenant_id=f.tenant,
        store=store,
        checkpoint=lambda: None,
        sources=lambda _: None,
    )


@pytest.mark.parametrize(
    "builder,namespace",
    [
        ("generic", "orcid"),
        ("source", "fda_application_number"),
        ("context", "openalex_author_id"),
        ("authority", "ror_id"),
    ],
)
def test_all_actual_builders_leave_no_live_mutations(
    owner_engine, access_fixture, builder, namespace
):
    f = access_fixture
    with Session(owner_engine) as session:
        contract = _prepare(session, session.get(Project, f.project), builder)
        before = _live(session, f.project)
    changes, dispatched = [], []
    with subscription(dispatched.append), Session(owner_engine) as session:
        assert (
            _preview(
                session, f, contract, lambda kind, rows: changes.extend((kind, r) for r in rows)
            )
            > 0
        )
    assert any(
        kind == "claim" and row["after"]["namespace_name"] == namespace for kind, row in changes
    )
    assert dispatched == []
    with Session(owner_engine) as session:
        assert _live(session, f.project) == before


@pytest.mark.parametrize(
    "escape",
    [
        "public",
        "session_commit",
        "sql_commit",
        "multi_commit",
        "connection_commit",
        "rollback",
        "private_commit_failure",
    ],
)
def test_preview_escape_or_private_commit_failure_rolls_back_every_live_effect(
    owner_engine, access_fixture, monkeypatch, escape
):
    f = access_fixture
    with Session(owner_engine) as session:
        contract = _prepare(session, session.get(Project, f.project), "generic")
        before = _live(session, f.project)
    original = shadow.run_builders

    def escaping(session, *args, **kwargs):
        original(session, *args, **kwargs)
        if escape == "public":
            session.execute(
                text(
                    "INSERT INTO public.entity_identifier_claims "
                    "SELECT * FROM pg_temp.entity_identifier_claims"
                )
            )
        elif escape == "session_commit":
            session.commit()
        elif escape == "sql_commit":
            session.execute(text("/* source checkpoint */ COMMIT"))
        elif escape == "multi_commit":
            session.execute(text("SELECT 1; /* source checkpoint */ COMMIT"))
        elif escape == "rollback":
            session.rollback()
        elif escape == "connection_commit":
            session.connection().commit()

    monkeypatch.setattr(shadow, "run_builders", escaping)

    def store(kind, rows):
        if escape == "private_commit_failure":
            with Session(owner_engine) as private:
                private.execute(
                    text("CREATE TEMP TABLE preview_parent(id integer PRIMARY KEY) ON COMMIT DROP")
                )
                private.execute(
                    text(
                        "CREATE TEMP TABLE preview_child(id integer REFERENCES preview_parent(id) "
                        "DEFERRABLE INITIALLY DEFERRED) ON COMMIT DROP"
                    )
                )
                private.execute(text("INSERT INTO preview_child VALUES(1)"))
                private.commit()  # A real deferred constraint failure at COMMIT.

    with (
        Session(owner_engine) as session,
        pytest.raises((shadow.PreviewIsolationError, IntegrityError)),
    ):
        _preview(session, f, contract, store)
    with Session(owner_engine) as session:
        assert _live(session, f.project) == before


@pytest.mark.parametrize("violation", ["primary_key", "namespace_fk"])
def test_shadow_preserves_real_writer_conflict_and_foreign_key_constraints(
    owner_engine, access_fixture, monkeypatch, violation
):
    f = access_fixture
    with Session(owner_engine) as session:
        contract = _prepare(session, session.get(Project, f.project), "authority")
        before = _live(session, f.project)

    def invalid(session, *args, **kwargs):
        if violation == "primary_key":
            session.execute(
                text("INSERT INTO entity_identifier_claims SELECT * FROM entity_identifier_claims")
            )
        else:
            session.execute(
                text("UPDATE entity_identifier_claims SET namespace_id=:id"), {"id": uuid.uuid4()}
            )

    monkeypatch.setattr(shadow, "run_builders", invalid)
    with Session(owner_engine) as session, pytest.raises(IntegrityError):
        _preview(session, f, contract, lambda *_: None)
    with Session(owner_engine) as session:
        assert _live(session, f.project) == before
