# External-task comparisons

The experimental comparison read returns two to four terminal ontology operation
runs that executed against the same immutable physical-world snapshot:

```http
GET /api/ontology/operation-runs/comparison?run_id=<uuid>&run_id=<uuid>
```

The caller must have `operation.run.read` for the project and must be allowed to
read every run's target entity. Lodge returns `404` when any selected run is
missing or outside the authorized project. It returns `422` when the selection
contains duplicate IDs, non-terminal runs, different tenants, branches, target
entities, site models, snapshot IDs or hashes, or malformed external-task
evidence.

Each alternative includes its complete validated spatial trajectory, evaluated
metrics, task identity, and available policy and evidence-manifest hashes. Only
metrics with the same name, display name, and unit across at least two
alternatives appear in `shared_metrics`.

Lodge does not select a winner. Sharing a snapshot does not prove that two runs
had the same task objective, constraints, or acceptable tradeoffs. Consumers
must inspect `same_task_type`, the task labels, trajectories, and governed
metrics before making an operational decision.
