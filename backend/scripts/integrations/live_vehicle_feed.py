"""Poll real or deterministic vehicle positions into the operational map."""

from __future__ import annotations

import argparse
import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session

import backend.modules.ontology  # noqa: F401 -- initialize ontology imports first
from backend.core.db.session import set_control_session_factory
from backend.models.registry import register_models
from backend.modules.ontology.geo.live_vehicle_feed import ingest_live_vehicle_observations
from backend.scripts.integrations.live_vehicle_sources import (
    fetch_mbta_vehicle_observations,
    simulated_vehicle_observations,
)
from backend.scripts.ontology.ontology_cli_db import (
    create_ontology_cli_engine,
    operator_by_email,
    operator_scope,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument(
        "--actor-email",
        required=True,
        help="the person the feed writes as; they need edit access to the project",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--mbta", action="store_true", help="Poll public MBTA vehicle positions")
    source.add_argument(
        "--simulate",
        action="store_true",
        help="Generate simulated shuttles on named Chicago road corridors",
    )
    parser.add_argument("--interval", type=float, default=20.0, help="Seconds between polls")
    parser.add_argument(
        "--iterations",
        type=int,
        default=1,
        help="Poll count; use 0 to continue until interrupted",
    )
    parser.add_argument("--vehicle-limit", type=int, default=25, help="MBTA vehicles per poll")
    parser.add_argument(
        "--seed-history",
        action="store_true",
        help="Write one hour of road-bound simulator history immediately",
    )
    args = parser.parse_args()
    if args.interval < 1:
        parser.error("--interval must be at least 1 second")
    if args.iterations < 0:
        parser.error("--iterations must be 0 or greater")
    if args.seed_history and not args.simulate:
        parser.error("--seed-history requires --simulate")

    register_models()
    engine = create_ontology_cli_engine()
    # Object storage records each write through this factory.
    set_control_session_factory(lambda: Session(engine))
    actor = operator_by_email(engine, args.actor_email, parser)
    if args.seed_history:
        args.iterations = 32
        history_start = datetime.now(timezone.utc) - timedelta(minutes=2 * (args.iterations - 1))
    else:
        history_start = None
    step = 0
    try:
        while args.iterations == 0 or step < args.iterations:
            observations = (
                fetch_mbta_vehicle_observations(limit=args.vehicle_limit)
                if args.mbta
                else simulated_vehicle_observations(
                    step=step,
                    observed_at=(
                        history_start + timedelta(minutes=2 * step)
                        if history_start is not None
                        else None
                    ),
                )
            )
            with operator_scope(actor, actor.tenant_id), Session(engine) as session:
                result = ingest_live_vehicle_observations(
                    session,
                    project_id=args.project_id,
                    observations=observations,
                    actor_id=actor.id,
                )
            step += 1
            print(
                f"poll={step} source={'mbta' if args.mbta else 'simulator'} "
                f"observations={result.observation_count} entities={result.entity_count} "
                f"datatable={result.datatable_id}"
            )
            if not args.seed_history and (args.iterations == 0 or step < args.iterations):
                time.sleep(args.interval)
    except KeyboardInterrupt:
        print("live vehicle feed stopped")


if __name__ == "__main__":
    main()
