# Governed engineering verification

External spatial tasks can bind measured results to ontology requirements with
`verification_criteria`. This makes a verification result traceable to the exact
requirement revision, site-model version, world snapshot, quantitative acceptance
threshold, verification method, and governed evidence file used in the run.

## Operation contract

Each verification criterion declares:

- `criterion_id`: a stable identifier inside the operation contract;
- `requirement_entity_id`: the project- and branch-scoped ontology requirement;
- optional `hazard_entity_ids`: project- and branch-scoped hazards whose exact
  revisions are evaluated by the same criterion;
- `metric_name`: a metric declared in `result_metric_requirements`;
- `method`: `analysis`, `demonstration`, `inspection`, or `test`;
- `evidence_output_name`: an external-task output whose downloaded bytes Lodge
  verifies before accepting it as evidence; and
- optional `maximum_snapshot_age_seconds`: the maximum permitted age of the
  frozen world snapshot at evaluation time.

One measured metric may support multiple requirement criteria. Every criterion
still retains its own requirement revision and disposition path.

```json
{
  "result_metric_requirements": [
    {
      "name": "final_position_error_m",
      "display_name": "Final position error",
      "unit": "m",
      "maximum": 0.2
    }
  ],
  "verification_criteria": [
    {
      "criterion_id": "position-accuracy",
      "requirement_entity_id": "00000000-0000-4000-8000-000000000001",
      "hazard_entity_ids": [
        "00000000-0000-4000-8000-000000000002"
      ],
      "metric_name": "final_position_error_m",
      "method": "test",
      "evidence_output_name": "position_trace",
      "maximum_snapshot_age_seconds": 3600
    }
  ]
}
```

Lodge computes pass/fail from the configured threshold and executor-reported
numeric value. It does not trust an executor-provided pass flag. The evidence
output is downloaded into a governed file and its bytes must match the declared
SHA-256 digest.

## Assessment and disposition

The persisted external-task result contains
`lodge.engineering-verification-assessment.v1`. Each row includes the frozen
requirement revision hash, method, evaluated metric and threshold, evidence file
and hash, and immutable site-model/world-snapshot basis.

A passing assessment has `decision_effect: evidence_only`. It never closes a
requirement or hazard automatically. Its closure state remains
`requires_human_disposition` until a separately authorized disposition records
the responsible reviewer and rationale.

An interactive human holding `operation.run.approve` may append a disposition
through `POST /api/ontology/operation-runs/{run_id}/verification-dispositions`.
The request accepts, rejects, or requests revision of one criterion against the
SHA-256 hash of the exact persisted assessment. Acceptance can mark only that
criterion's bound requirement as verified and its explicitly bound hazards as
closed. Agents, service accounts, stale assessments, failed criteria, and
unbound subjects cannot close engineering state.

`GET /api/ontology/operation-runs/{run_id}/verification-dispositions` returns
the append-only review history and a compact requirement-to-test traceability
matrix. Each row correlates the requirement and hazards with the verification
method, acceptance metric, governed evidence, current refresh status, and human
disposition. A repeated POST with the same `request_id` and identical content
returns the original record; reusing it with different content fails closed.

Missing metrics, missing governed evidence, or an expired snapshot produce an
`indeterminate` criterion and fail the operation closed. Failed and indeterminate
runs retain their complete result and downloaded evidence for audit.

## Refresh detection and pipelines

Operation-run reads attach `lodge.engineering-verification-refresh.v1` to each
assessment. The status becomes `refresh_required` when any of these inputs no
longer matches the recorded basis:

- the requirement was revised or archived;
- a bound hazard was revised, archived, or became unavailable;
- the model revision was superseded;
- the governed evidence file disappeared or its digest changed; or
- the world snapshot exceeded the criterion's maximum age.

A bounded scheduler rechecks due assessments on Main and every active project
branch. It stores the latest status, exact reasons, check time, assessment hash,
and a deterministic refresh fingerprint. The fingerprint excludes the check
clock but includes the current requirement or hazard revision, evidence digest,
and superseding model identifier. Repeated checks of the same basis therefore
stay quiet, while a second revision produces a distinct auditable change.

The `ontology.verification.assessed` domain event is persisted for every new
assessment. Operational pipelines can subscribe to it to route human review,
schedule evidence refresh, or update a decision package without treating the
assessment itself as approval.

Every newly appended human disposition emits
`ontology.verification.dispositioned`. Later input revisions do not delete or
rewrite that decision; they make its effective traceability status
`refresh_required` until new governed evidence is evaluated and dispositioned.
The first observation of each changed invalidation fingerprint also emits
`ontology.verification.refresh_required`, which operational pipelines can use
to create a review task or refresh workflow. The scanner never reruns the test,
substitutes evidence, broadens an acceptance envelope, or approves a package.
