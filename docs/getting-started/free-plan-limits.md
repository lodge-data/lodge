---
title: Lodge Free limits
description: Understand storage, compute, AI, user, and project enforcement in Lodge Free.
---

# Lodge Free limits

Lodge Free is bounded so a user can evaluate the complete product without creating unbounded infrastructure or model
spend.

| Resource | Included limit | Window | Enforcement point |
| --- | ---: | --- | --- |
| Users | 1 | Lifetime | Membership creation |
| Projects | 1 | Lifetime | Project creation |
| Object storage | 5 GB | Current physical usage | Before object writes |
| Transform compute | 120 minutes | Calendar month | Before and after SQL/Python execution |
| Model input + output | 5,000,000 tokens | Aggregate lifetime | Before model dispatch and in usage ledger |
| Generative model | The included Lodge Free model | Fixed | Model resolution and dispatch |

## AI tokens

Input and output tokens count together. Lodge calculates consumed allowance from the append-only usage ledger used by
tenant reporting; a client-provided counter cannot grant capacity. The request is refused before dispatch when the
known aggregate allowance is exhausted. Final measured usage is still recorded, including a request that crosses the
remaining boundary.

Free tenants resolve generative agent work to the included Lodge Free model. Changing a client model
preference does not bypass the tenant override. Embedding and retrieval infrastructure is accounted separately from
generative chat policy.

## Storage

Storage counts physical bytes under the tenant's isolated object prefix. Lodge checks projected usage before a write,
including replacement behavior. Removing stored objects returns capacity after the deletion is reflected in usage.

PostgreSQL metadata is not presented as free object-storage capacity. The product limit applies to the file and table
materializations that create material storage cost.

## Transform compute

SQL and Python transform execution consumes measured wall-clock compute in milliseconds. The monthly allowance is
checked before work begins and charged from actual runtime. A transform that reaches the boundary cannot start
additional work until the next monthly window.

## Failure behavior

Enforcement fails closed. If Lodge cannot read metering state, confirm tenant-scoped storage, or resolve the included
model and provider credential, the corresponding request is rejected instead of running unmetered.

Plan-limit errors do not delete project data. Upgrade or remove storage-consuming assets as appropriate; model-token
capacity is lifetime and does not reset.
