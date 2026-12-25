---
title: Governance
description: Control project access, policy, provenance, approvals, exports, and audit evidence.
---

# Governance

Governance is enforced where data is read and actions are applied. Lodge does not rely on a hidden page, disabled
button, or model prompt to protect a project boundary. The working surfaces for
day-to-day change control are described in
[Branches and approvals](./branches-and-approvals.md); this page covers the
policy model behind them.

## Access model

Authentication establishes the user and tenant. Project membership and roles grant capabilities. Protected API routes
verify the capability appropriate to the requested metadata, content, write, export, publish, application, ontology,
or administrative operation.

## Policy controls

Project and tenant policy can control export, publication, data classification, identity requirements, provider use,
retention, and workflow execution. Policy checks happen before the domain write or external effect.

## Provenance and audit

Provenance answers how a value or asset was produced. Audit answers who or what requested a change, in which context,
and with what result. Operational workflows require both: lineage without actor history cannot explain a decision, and
an actor log without source evidence cannot justify it.

## Approval

Approval-aware operations persist the requested parameters and target state. Reviewers can approve, reject, edit where
the contract allows, or request revision. Execution records reference the approved run so the effect cannot silently
substitute different inputs.

## Branches and change isolation

Project branches can isolate supported changes from Main while preserving branch-aware visibility and provenance.
Branch IDs are carried through models and route context; a branch-owned asset must not mutate its inherited Main row.

## Review checklist

Before operationalizing a workflow, verify least-privilege membership, source access, object identity, export policy,
operation source states, approval policy, side effects, reversal, retention, and evidence readability.

See [Security and isolation](../architecture-center/security-and-isolation.md) and
[Provenance and audit](../architecture-center/provenance-and-audit.md).

## Govern a new operational workflow

1. Identify the owning tenant and project and list the people or service identities that need access.
2. Assign the minimum project roles, then test one allowed request and one denied request with representative users.
3. Classify source assets and configure applicable export, publication, provider, consent, and retention policy before
   processing data.
4. Inspect the source-to-object lineage and verify exact locators for values that will drive decisions.
5. Review every operation's target type, allowed states, parameters, approval rule, side effect, and reversal.
6. Execute a representative operation and confirm the audit event, operation run, state transition, actor, and source
   evidence agree.
7. Export the evidence an auditor would need and verify that the export itself obeys policy and redaction.

The expected result is not merely a visible lock icon. Unauthorized reads and writes fail at the server boundary;
authorized changes retain actor, policy context, input, evidence, outcome, and later reversal without exposing another
tenant's resource existence.

## Review questions

| Question | Evidence |
| --- | --- |
| Who can see the data? | Tenant, project membership, effective capabilities, and marking/redaction policy |
| Why does this value exist? | Source asset, materialization, locator, mapping/transform/model step |
| Who changed it? | Authenticated actor, operation or domain event, timestamp, parameters, result |
| Was a human decision required? | Persisted approval state and exact approved run |
| Can it leave the project? | Export/publication policy evaluation and resulting audit record |
| Can it be reversed? | Explicit reversal operation or documented irreversible control and approval |

## Common failures

- A disabled button with an API that still accepts the write is an authorization defect. Stop using the workflow until
  the server gate is fixed.
- A citation that ends at a generated summary is insufficient for a source-backed claim. Continue to the original
  locator.
- Editing a current-state row to “undo” an action destroys history. Use a reversal operation that appends a new event.
- A branch is not a second tenant. Branch controls isolate supported project changes but do not grant new authority.

For detailed authentication behavior, see [authorization](../auth/authorization.md) and
[session management](../auth/session-management.md).
