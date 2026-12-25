"""Owner-privileged operations the runtime role requests through migration 0630."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.db.owner_operations import (
    analyze_table,
    create_asset_table,
    drop_asset_table,
    truncate_materialization_scratch,
)
from backend.core.vectors.pgvector import PGVECTOR_IVFFLAT_MAX_DIMENSIONS
from backend.modules.ontology.tabular_mapping.materialization.scratch_tables import SCRATCH_TABLES


def _asset_name() -> str:
    return f"data_{uuid.uuid4().hex[:8]}_owner_ops_probe"


def _exists(session: Session, name: str) -> bool:
    return session.execute(text("SELECT to_regclass(:n) IS NOT NULL"), {"n": name}).scalar_one()


def test_asset_tables_are_created_and_dropped_inside_the_callers_transaction(
    engine: Engine,
) -> None:
    name = _asset_name()
    with Session(engine) as session:
        create_asset_table(session, name, [("label", "TEXT"), ("score", "DOUBLE PRECISION")])
        session.execute(text(f'INSERT INTO "{name}" VALUES (:l, :s)'), {"l": "a", "s": 1.5})
        assert session.execute(text(f'SELECT count(*) FROM "{name}"')).scalar_one() == 1
        session.rollback()
        assert not _exists(session, name)

    with Session(engine) as session:
        create_asset_table(session, name, [("label", "TEXT")])
        session.commit()
    try:
        with Session(engine) as session:
            drop_asset_table(session, name)
            session.commit()
            assert not _exists(session, name)
    finally:
        with Session(engine) as session:
            drop_asset_table(session, name)
            session.commit()


@pytest.mark.parametrize(
    "name",
    ["entities", "data_tables", "data_short_x", 'data_12345678_x"; DROP TABLE entities; --'],
)
def test_asset_functions_refuse_names_outside_the_datatable_namespace(
    db_session: Session, name: str
) -> None:
    with pytest.raises(DBAPIError):
        drop_asset_table(db_session, name)
    db_session.rollback()
    with pytest.raises(DBAPIError):
        create_asset_table(db_session, name, [("label", "TEXT")])
    db_session.rollback()


@pytest.mark.parametrize(
    "column_type",
    ["TEXT); DROP TABLE entities; --", "not_a_real_type", "pg_temp.evil", "text' || 'x"],
)
def test_asset_columns_accept_only_resolvable_builtin_types(
    db_session: Session, column_type: str
) -> None:
    with pytest.raises(DBAPIError):
        create_asset_table(db_session, _asset_name(), [("label", column_type)])
    db_session.rollback()


def test_typmod_and_array_column_types_round_trip(db_session: Session) -> None:
    name = _asset_name()
    create_asset_table(
        db_session,
        name,
        [("code", "character varying(12)"), ("amount", "numeric(10,2)"), ("tags", "text[]")],
    )
    types = (
        db_session.execute(
            text(
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid = CAST(:n AS regclass) AND attnum > 0 ORDER BY attnum"
            ),
            {"n": name},
        )
        .scalars()
        .all()
    )
    assert types == ["character varying(12)", "numeric(10,2)", "text[]"]


def _ensure_vector_collection(session: Session, name: str, dimension: int) -> None:
    session.execute(
        text("SELECT lodge_ensure_vector_collection(:name, :dimension, :max_dimension)"),
        {"name": name, "dimension": dimension, "max_dimension": PGVECTOR_IVFFLAT_MAX_DIMENSIONS},
    )


def _vector_index_method(session: Session, name: str) -> str | None:
    return session.execute(
        text(
            "SELECT am.amname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
            "JOIN pg_am am ON am.oid = c.relam "
            "WHERE i.indrelid = CAST(:n AS regclass) AND c.relname = :index"
        ),
        {"n": name, "index": f"idx_{name}_embedding"},
    ).scalar_one_or_none()


@pytest.mark.parametrize(
    ("dimension", "index_method"),
    [(1536, "ivfflat"), (PGVECTOR_IVFFLAT_MAX_DIMENSIONS + 1, None)],
)
def test_vector_collections_index_only_supported_dimensions(
    db_session: Session, dimension: int, index_method: str | None
) -> None:
    name = f"owner_ops_vectors_{uuid.uuid4().hex[:8]}"
    _ensure_vector_collection(db_session, name, dimension)
    _ensure_vector_collection(db_session, name, dimension)
    vector_type = db_session.execute(
        text(
            "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
            "WHERE attrelid = CAST(:n AS regclass) AND attname = 'embedding'"
        ),
        {"n": name},
    ).scalar_one()
    assert vector_type == f"vector({dimension})"
    assert _vector_index_method(db_session, name) == index_method


@pytest.mark.parametrize("name", ["Upper", "x; DROP TABLE entities", "a" * 64])
def test_vector_collection_names_are_validated(db_session: Session, name: str) -> None:
    with pytest.raises(DBAPIError):
        _ensure_vector_collection(db_session, name, 8)
    db_session.rollback()


def test_analyze_accepts_permanent_public_tables_only(db_session: Session) -> None:
    analyze_table(db_session, "entities")
    db_session.execute(text("CREATE TEMP TABLE owner_ops_temp_probe (id int)"))
    with pytest.raises(DBAPIError):
        analyze_table(db_session, "owner_ops_temp_probe")
    db_session.rollback()
    with pytest.raises(DBAPIError):
        analyze_table(db_session, "entities; DROP TABLE entities")
    db_session.rollback()


def test_scratch_truncation_reports_whether_it_ran(db_session: Session) -> None:
    assert truncate_materialization_scratch(db_session) is True


def test_scratch_function_covers_exactly_the_reclaimed_tables(db_session: Session) -> None:
    source = db_session.execute(
        text("SELECT prosrc FROM pg_proc WHERE proname = 'lodge_truncate_materialization_scratch'")
    ).scalar_one()
    for table in SCRATCH_TABLES.values():
        assert f"'{table}'" in source


def test_a_temporary_catalog_shadow_cannot_steer_the_checks(db_session: Session) -> None:
    # Without pg_temp last in the pinned search_path, this temp table would
    # answer the function's unqualified pg_class lookup.
    db_session.execute(
        text(
            "CREATE TEMP TABLE pg_class AS SELECT 'public'::regnamespace AS relnamespace, "
            "'owner_ops_no_such_table'::name AS relname, 'r'::\"char\" AS relkind, "
            "'p'::\"char\" AS relpersistence"
        )
    )
    with pytest.raises(DBAPIError, match="not an analyzable public table"):
        analyze_table(db_session, "owner_ops_no_such_table")
    db_session.rollback()


def test_every_security_definer_function_pins_its_search_path(db_session: Session) -> None:
    unpinned = (
        db_session.execute(
            text(
                "SELECT p.proname FROM pg_proc p "
                "WHERE p.prosecdef AND p.pronamespace = 'public'::regnamespace "
                "AND NOT EXISTS (SELECT 1 FROM unnest(coalesce(p.proconfig, '{}')) c "
                "                WHERE c LIKE 'search_path=%pg_temp')"
            )
        )
        .scalars()
        .all()
    )
    assert unpinned == []


def test_privileged_functions_are_not_executable_by_public(db_session: Session) -> None:
    public_callable = (
        db_session.execute(
            text(
                "SELECT p.proname FROM pg_proc p "
                "WHERE p.prosecdef AND p.pronamespace = 'public'::regnamespace "
                "AND has_function_privilege('public', p.oid, 'EXECUTE')"
            )
        )
        .scalars()
        .all()
    )
    assert public_callable == []
