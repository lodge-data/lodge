# Operational map live feed

The live-vehicle ingestion seam accepts normalized fixes with a stable source,
vehicle ID, timestamp, coordinates, and optional route, bearing, label, and
status. It stores fixes in a project-owned DataTable, materializes stable
ontology entities, exposes their timestamped tracks to replay, maps reported
status into operational state, and publishes project-scoped map invalidations.

Source adapters are deliberately separate from ingestion. Lodge includes an
MBTA adapter for public real-world validation and a deterministic Chicago loop
for repeatable local testing. A production connector should translate its
provider payload into `VehicleObservation`; it does not need to reproduce the
DataTable, ontology, state, or realtime behavior.

## Local testing

Run the deterministic feed against the local project while the API, frontend,
and realtime service are running:

```bash
./scripts/dev-local-env.sh -- \
  uv run --no-project --python 3.12 \
  --with-requirements backend/requirements.txt \
  python -m backend.scripts.integrations.live_vehicle_feed \
  --project-id <project-id> --actor-email <your-email> --simulate --iterations 0 --interval 10
```

Run a bounded public MBTA sample instead:

```bash
./scripts/dev-local-env.sh -- \
  uv run --no-project --python 3.12 \
  --with-requirements backend/requirements.txt \
  python -m backend.scripts.integrations.live_vehicle_feed \
  --project-id <project-id> --actor-email <your-email> --mbta --iterations 6 --interval 20
```

The feed writes as the person in `--actor-email`, who needs edit access to the
project.

Use the map's Live mode to observe invalidations and switch to replay to inspect
the accumulated path. Repeating an identical provider snapshot is idempotent;
the fix key is source, vehicle ID, and observation timestamp.
