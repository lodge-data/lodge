"""Machine intake worker: holds the broker connections for MQTT machine telemetry.

``python -m backend.workers.machine_intake`` runs the supervisor until SIGTERM.
``python -m backend.workers.machine_intake adopt`` gives every machine telemetry
connector that is in no pipeline its live pipeline and declares each stream
mapping's entity key as an identifier (run once after migration 0664; repeating
it changes nothing).
Re-applying retained messages under a changed mapping needs no command: clear
the connector's stream cursor and its pipeline reads the ledger again.
"""

from __future__ import annotations

import argparse
import logging
import signal
import threading

from prometheus_client import start_http_server
from sqlmodel import create_engine

import backend.core.db.access_settings  # noqa: F401 -- installs identity stamping
import backend.modules.ontology  # noqa: F401 -- initialize ontology imports first
from backend.config import settings
from backend.core.clients.pg_keepalives import PG_KEEPALIVE_CONNECT_ARGS
from backend.core.observability.logging import quiet_noisy_sdk_loggers
from backend.models.registry import register_models
from backend.modules.machine_intake.supervisor import Supervisor

logger = logging.getLogger("lodge.machine_intake")


def _engine():
    return create_engine(
        settings.database_url.replace("+asyncpg", ""),
        pool_size=4,
        max_overflow=4,
        pool_pre_ping=True,
        pool_recycle=1800,
        connect_args=PG_KEEPALIVE_CONNECT_ARGS,
    )


def _paho_client(client_id: str):
    import paho.mqtt.client as mqtt

    from backend.modules.machine_intake.guarded_client import GuardedClient

    return GuardedClient(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=client_id,
        clean_session=False,
        protocol=mqtt.MQTTv311,
    )


def serve() -> int:
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    start_http_server(settings.machine_intake_metrics_port)
    engine = _engine()
    supervisor = Supervisor(
        engine,
        client_factory=_paho_client,
        flush_seconds=settings.machine_intake_flush_seconds,
        flush_messages=settings.machine_intake_flush_messages,
    )
    logger.info("Machine intake worker started")
    supervisor.run(stop)
    engine.dispose()
    logger.info("Machine intake worker stopped")
    return 0


def adopt() -> int:
    from sqlmodel import Session

    from backend.modules.machine_intake.adoption import adopt_connectors, adopt_identity_claims

    engine = _engine()
    result = adopt_connectors(lambda: Session(engine))
    for connector_id, definition_id in result.created:
        print(f"connector {connector_id}: created live pipeline {definition_id}")
    for connector_id in result.already_piped:
        print(f"connector {connector_id}: already in a pipeline, left unchanged")
    for connector_id, reason in result.failed:
        print(f"connector {connector_id}: not adopted: {reason}")
    for mapping_id in adopt_identity_claims(lambda: Session(engine)):
        print(f"mapping {mapping_id}: entity key declared as an identifier")
    engine.dispose()
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    quiet_noisy_sdk_loggers()
    register_models()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", choices=["serve", "adopt"], default="serve")
    if parser.parse_args(argv).command == "adopt":
        return adopt()
    return serve()


if __name__ == "__main__":
    raise SystemExit(main())
