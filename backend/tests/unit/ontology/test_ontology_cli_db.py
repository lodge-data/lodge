from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from backend.scripts.ontology.ontology_cli_db import (
    connection_capacity_error_payload,
    create_ontology_cli_engine,
)


def test_ontology_cli_engine_does_not_reserve_idle_pool_connections() -> None:
    engine = create_ontology_cli_engine()

    assert isinstance(engine.pool, NullPool)
    assert "+asyncpg" not in str(engine.url.drivername)


def test_connection_capacity_error_payload_classifies_saturated_postgres() -> None:
    payload = connection_capacity_error_payload(
        OperationalError(
            statement="select 1",
            params=None,
            orig=Exception("FATAL: sorry, too many clients already"),
        )
    )

    assert payload == {
        "status": "error",
        "error": "database_connection_capacity_exhausted",
        "message": (
            "Postgres has no available connection slots. Retry after active crawls, "
            "workers, or dev servers release connections."
        ),
    }


def test_connection_capacity_error_payload_ignores_unrelated_operational_errors() -> None:
    payload = connection_capacity_error_payload(
        OperationalError(
            statement="select 1",
            params=None,
            orig=Exception("server closed the connection unexpectedly"),
        )
    )

    assert payload is None
