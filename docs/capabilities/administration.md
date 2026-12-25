---
hide_table_of_contents: true
title: Administration
description: Manage tenant users, projects, models, connectors, usage, policy, backups, and operational health.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Administration

Tenant administrators manage their workspace. Platform operators manage cross-tenant deployment configuration. Lodge
keeps these boundaries separate so a tenant administrator cannot change global providers, system retention, or another
tenant's resources.

<AnnotatedScreenshot
  src="/img/admin/admin-dashboard.png?v=fc420b4262c2"
  width={990}
  alt="The admin dashboard."
  caption="The admin dashboard: at-a-glance counts, attention items, dependency health, and navigation cards for every admin page."
  callouts={[]}
/>

## Tenant administration

Tenant administrators can manage users, project membership, allowed tenant settings, connector configurations,
credentials, and visible usage according to deployment policy. Project roles should grant the smallest capability set
needed for each person's work.

## Platform operations

Authorized system operators manage tenant provisioning, global model registry and credentials, email delivery,
scheduled tasks, backups, incident response, deployment configuration, OIDC domain verification, SCIM mapping, and
cross-tenant usage controls.

## Models and quotas

Registering a model makes the provider/model combination resolvable; it does not grant a tenant unbounded use. Tenant
policy, config overrides, provider credentials, metering, and quota checks all need to agree before dispatch.

Project model assets use separate compute controls from generative provider models. Tenant administrators register
version-pinned Azure ML compute profiles and scale-to-zero serving profiles, then attach tenant- or project-scoped
policies for allowed profiles and regions, concurrency, request volume, and monthly/per-operation cost ceilings. See
[Models](./models.md).

## Long-running jobs

Administrative work that can outlive a request runs through workers with persisted status, progress, terminal error,
and cancellation. Operators should be able to determine what is running, who started it, and whether it is safe to
retry.

## Lodge Free

A free workspace has one verified tenant administrator. User and project creation are blocked above one. The included
model and resource limits are plan policy, not user preferences, and visible settings cannot override runtime
enforcement.

Private deployments add the identity, network, provider, retention, backup, and recovery controls agreed for that
environment.

## Administration checklist

Use this sequence when bringing a project into regular use:

1. Open **Admin → Users** and confirm every active account has the intended tenant and administrative role.
2. Open **Admin → Projects**, select the project, and verify its members. Grant the smallest role that supports each
   person's job; a project URL is not a membership grant.
3. Open **Admin → Providers** and test required credentials. Then open **Admin → Models** and enable only models the
   deployment intends to offer.
4. Open **Admin → Model Usage** and verify recent usage is attributed to the correct tenant, project, user, provider, and
   model. Configure applicable quotas before enabling an expensive recurring job.
5. Review connector credentials, schedules, failure state, and last successful output.
6. Confirm backups and recovery evidence for the deployment, then review **Audit** for the configuration changes you
   just made.

The expected result is a project whose users can reach only their assigned capabilities, whose model and connector
dependencies report healthy, and whose usage and administrative changes are visible to operators.

## Common failures

| Symptom | Check | Resolution |
| --- | --- | --- |
| A user cannot open a project | Tenant binding, project membership, and effective role | Add or correct membership; do not bypass the project gate with an admin-only URL |
| A model is visible but cannot run | Provider credential, model enabled state, tenant model policy, and quota | Make all four agree, then retry the original request |
| A job remains queued | Worker health, persisted progress, lease/heartbeat, and cancellation state | Restore the worker or cancel and retry through the job control surface |
| Usage appears under the wrong tenant | Request tenant context and owning project | Stop the workflow and correct scope before allowing more writes |
| Deleting a project is blocked | Downstream assets, policy, or active work | Inspect dependencies and cancel active work; export before any destructive lifecycle action |

## Detailed guides

- [Users and projects](../admin-panel/users-and-projects.md)
- [Providers and models](../admin-panel/llm-models.md)
- [Scheduled tasks](../admin-panel/scheduled-tasks.md)
- [Audit and logs](../admin-panel/audit-and-logs.md)
- [Backups](../admin-panel/backups.md)
