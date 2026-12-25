"""Native entity-profile parity and idempotency checks."""

import importlib
import uuid
from datetime import UTC, datetime

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.native_bulk import materialize_profiles_set_based
from backend.modules.ontology.entity_profiles.service import (
    materialize_entity_profile,
    materialize_entity_profiles_for_ids,
    update_entity_profile_overrides,
)
from backend.tests.support.owner_privileges import schema_owner


@pytest.fixture(scope="module", autouse=True)
def _install_native_profile_migration_helpers(engine: Engine) -> None:
    """The migrated test database has the profile helpers and its aware clocks.

    Replaying the early migrations over it would put back superseded helpers.
    """

    with engine.connect() as connection:
        installed = connection.execute(
            text(
                "SELECT count(*) FROM pg_proc WHERE proname IN ("
                "'lodge_canonical_jsonb_text', 'lodge_profile_timestamptz_text')"
            )
        ).scalar_one()
        clocks = connection.execute(
            text(
                "SELECT DISTINCT data_type FROM information_schema.columns "
                "WHERE table_name IN ('entities', 'entity_document_contributions') "
                "AND column_name IN ('created_at', 'updated_at', 'archived_at')"
            )
        ).scalars()
        assert list(clocks) == ["timestamp with time zone"]
        assert installed == 2


def _profile_state(profile: EntityProfile) -> dict[str, object]:
    """Comparable persisted output, excluding write-time bookkeeping."""

    return {
        "display_name": profile.display_name,
        "summary": profile.summary,
        "profile_properties": profile.profile_properties,
        "claim_groups": profile.claim_groups,
        "conflicts": profile.conflicts,
        "provenance_summary": profile.provenance_summary,
        "source_counts": profile.source_counts,
        "generated_fields": profile.generated_fields,
        "user_overrides": profile.user_overrides,
        "action_writeback": profile.action_writeback,
        "user_override_fields": profile.user_override_fields,
        "freshness_status": profile.freshness_status,
        "source_fingerprint": profile.source_fingerprint,
        "last_source_at": profile.last_source_at,
        "last_user_edit_at": profile.last_user_edit_at,
        "projection_run_id": profile.projection_run_id,
    }


def test_timestamp_helper_normalizes_a_non_utc_session(db_session: Session) -> None:
    db_session.execute(text("SET LOCAL TIME ZONE 'America/Chicago'"))
    rendered = db_session.execute(
        text("SELECT public.lodge_profile_timestamptz_text(CAST(:value AS timestamptz))"),
        {"value": datetime(2026, 9, 4, 12, 3, 4, 120000, tzinfo=UTC)},
    ).scalar_one()

    assert rendered == "2026-09-04T12:03:04.120000+00:00"


def test_0533_repairs_the_earliest_stamped_0530_helpers(db_session: Session) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0533_profile_timestamp_precision"
    )
    with schema_owner(db_session):
        db_session.execute(text("DROP FUNCTION public.lodge_profile_json_string(text)"))
        db_session.execute(
            text(
                "CREATE FUNCTION public.lodge_profile_digest_step(state bytea, item text) "
                "RETURNS bytea LANGUAGE sql IMMUTABLE AS "
                "$$ SELECT digest(COALESCE(state, ''::bytea) "
                "|| convert_to(item, 'UTF8'), 'sha256') $$; "
                "CREATE AGGREGATE public.lodge_profile_digest(text) "
                "(SFUNC = public.lodge_profile_digest_step, STYPE = bytea); "
                "CREATE OR REPLACE FUNCTION public.lodge_profile_timestamp_text(value timestamp) "
                "RETURNS text LANGUAGE sql IMMUTABLE STRICT AS $$ "
                "SELECT rtrim(rtrim(to_char(value, "
                "'YYYY-MM-DD\"T\"HH24:MI:SS.US'), '0'), '.') $$; "
                "CREATE OR REPLACE FUNCTION "
                "public.lodge_profile_timestamptz_text(value timestamptz) "
                "RETURNS text LANGUAGE sql IMMUTABLE STRICT AS $$ "
                "SELECT rtrim(rtrim(to_char(value AT TIME ZONE 'UTC', "
                "'YYYY-MM-DD\"T\"HH24:MI:SS.US'), '0'), '.') || '+00:00' $$"
            )
        )
        original_operation = migration.op
        try:
            migration.op = Operations(MigrationContext.configure(db_session.connection()))
            migration.upgrade()
        finally:
            migration.op = original_operation

    repaired = db_session.execute(
        text(
            "SELECT public.lodge_profile_json_string('Ω'), "
            "public.lodge_profile_timestamp_text(timestamp '2026-09-04 12:03:04.120000'), "
            "to_regprocedure('public.lodge_profile_digest(text)') IS NULL, "
            "(SELECT array_agg(DISTINCT proconfig) FROM pg_proc WHERE oid IN ("
            "'public.lodge_profile_json_string(text)'::regprocedure, "
            "'public.lodge_profile_timestamp_text(timestamp)'::regprocedure, "
            "'public.lodge_profile_timestamptz_text(timestamptz)'::regprocedure))"
        )
    ).one()
    assert repaired[0] == '"\\u03a9"'
    assert repaired[1] == "2026-09-04T12:03:04.120000"
    assert repaired[2] is True
    assert repaired[3] == [["search_path=pg_catalog, public"]]


def test_native_profile_second_run_reuses_without_writing(
    db_session: Session,
    project: Project,
) -> None:
    recorded_stages: list[tuple[str, int | None]] = []
    settings_before = db_session.execute(
        text(
            "SELECT current_setting('enable_nestloop'), current_setting('work_mem'), "
            "current_setting('max_parallel_workers_per_gather')"
        )
    ).one()
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="account",
        canonical_name="Acme",
        aliases=[],
        properties={},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.commit()

    first = materialize_profiles_set_based(
        db_session,
        [entity.id],
        stage_recorder=lambda name, _started_at, items: recorded_stages.append((name, items)),
    )
    db_session.commit()
    first_xmin = db_session.execute(
        text("SELECT xmin::text FROM entity_profiles WHERE entity_id = :entity_id"),
        {"entity_id": str(entity.id)},
    ).scalar_one()

    second = materialize_profiles_set_based(db_session, [entity.id])
    db_session.commit()
    second_xmin = db_session.execute(
        text("SELECT xmin::text FROM entity_profiles WHERE entity_id = :entity_id"),
        {"entity_id": str(entity.id)},
    ).scalar_one()
    settings_after = db_session.execute(
        text(
            "SELECT current_setting('enable_nestloop'), current_setting('work_mem'), "
            "current_setting('max_parallel_workers_per_gather')"
        )
    ).one()

    assert first.profiles_materialized == 1
    assert second.profiles_reused == 1
    assert second.profiles_refreshed == 0
    assert first_xmin == second_xmin
    assert settings_after == settings_before
    assert recorded_stages == [
        ("entity_profiles.stage_sources", 1),
        ("entity_profiles.alias_update", 1),
        ("entity_profiles.stage_state", 1),
        ("entity_profiles.native_sql", 1),
    ]


def test_native_profile_matches_independent_python_rebuild_for_hostile_sources(
    db_session: Session,
    project: Project,
) -> None:
    timestamp = datetime(2026, 9, 4, 12, 3, 4, 120000, tzinfo=UTC)
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="account",
        canonical_name='Acme "north" Ω',
        aliases=["zeta", "line\nfeed", "éclair"],
        properties={
            "plain": 'slash\\quote"control\n',
            "tiny_float": 1e-7,
            "é_property": {"nested": [None, True, "🚀"]},
            "__lodge_reserved_probe__": {"classification": "restricted"},
        },
        context_summary='Context\nwith Ω and \\".',
        mention_count=3,
        created_at=timestamp,
        updated_at=timestamp,
    )
    db_session.add(entity)
    db_session.flush()
    materialize_entity_profile(db_session, entity, generate_llm_summary=False)
    update_entity_profile_overrides(
        db_session,
        entity,
        actor_id=None,
        authority="system",
        display_name="Curated Ω",
        summary="Curated\nsummary",
        aliases=["override Ω", 'quote " and slash \\'],
        properties={"override_only_Ω": {"line": "one\ntwo"}},
    )
    for index, (source_kind, fingerprint, status) in enumerate(
        [
            ("datatable", "a" * 64, "active"),
            ("source_Ω\n", "f" * 64, "inactive"),
        ]
    ):
        db_session.add(
            OntologyPropertyProvenance(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                property_name="é_property",
                value_fingerprint=fingerprint,
                value_type="object",
                source_kind=source_kind,
                source_id=uuid.uuid4(),
                source_locator={"row": f'line\n{index} " Ω'},
                identity_values={"hostile": "\\\nΩ"},
                emitter={"kind": "test"},
                status=status,
                confidence=0.75 + index / 10,
                created_at=timestamp,
                updated_at=timestamp,
            )
        )
    profile = db_session.exec(
        select(EntityProfile).where(EntityProfile.entity_id == entity.id)
    ).one()
    profile.freshness_status = "stale"
    db_session.add(profile)
    db_session.commit()

    native = materialize_profiles_set_based(db_session, [entity.id])
    db_session.commit()
    native_profile = db_session.exec(
        select(EntityProfile).where(EntityProfile.entity_id == entity.id)
    ).one()
    native_state = _profile_state(native_profile)

    native_profile.source_fingerprint = "force-independent-python-rebuild"
    native_profile.freshness_status = "stale"
    db_session.add(native_profile)
    db_session.commit()
    python = materialize_entity_profiles_for_ids(
        db_session,
        [entity.id],
        generate_llm_summaries=False,
        large_run=False,
    )
    db_session.commit()
    python_profile = db_session.exec(
        select(EntityProfile).where(EntityProfile.entity_id == entity.id)
    ).one()

    assert native.profiles_refreshed == 1
    assert python.profiles_refreshed == 1
    assert native_state == _profile_state(python_profile)
    assert python_profile.provenance_summary["property_count"] == 4
