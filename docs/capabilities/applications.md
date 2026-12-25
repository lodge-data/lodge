---
title: Applications
description: Build compact operational applications on ontology objects, relationships, evidence, and actions.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Applications

Applications turn shared project data into focused operator workflows. An operational application does more than
display metrics: it identifies work, provides decision context, applies a governed action, and makes the result and
evidence reviewable.

<AnnotatedScreenshot
  src="/img/getting-started/logistics-control-current.png?v=7f1e0249f53e"
  alt="An operational logistics application built in Lodge."
  caption="An operational application: a status strip, a native map, a bounded inspector with valid next actions, and a dense alert table."
  callouts={[]}
/>

## App Workspaces

An App Workspace stores project-owned React source files, dependencies, revision, builder identity, and preview
diagnostics. Lodge builds the source in an isolated preview and provides a project-scoped SDK bridge at runtime.

The bridge exposes bounded capabilities such as listing operational objects, reading lifecycle and evidence, applying
an operation, and refreshing data. The host verifies the current user and project capability for every call; iframe
code is not trusted merely because it was saved in the project.

## Native Lodge styling

Generated applications use Lodge's design system by default, not a separate app theme. The preview supplies the
current Lodge typography, semantic surface and text colors, borders, radius, focus ring, chart colors, active light or
dark mode, and tenant branding. App source should use those semantic tokens and Lodge's compact workbench patterns.

Do not add a custom font, fixed palette, theme-token overrides, gradients, glass effects, decorative shadows,
marketing spacing, or rounded card grids unless the operator explicitly asks for a different visual direction. A
custom workflow layout is expected; a second design system is not.

## Recommended application pattern

Use a compact split-pane workbench:

1. A stable queue or canvas presents the active work set.
2. Selection opens a bounded inspector with plain-language context.
3. Relationships provide the surrounding business facts.
4. Evidence explains where the facts came from.
5. One valid primary action advances the workflow.
6. History and reversal are available without crowding the default view.

The Logistics Control tutorial app follows this pattern. It reads Delivery exception objects and their linked Supplier,
Facility, and Shipment, embeds Lodge's native geographic pane, filters on lifecycle state, and submits typed operation
names rather than changing properties directly. Applying the El Paso recovery route changes the linked Shipment's
provider-backed road plan and the exception's calculated delay and production exposure.

## Runtime data

Keep scenario data in tables and ontology objects. Application code should express reusable presentation and
interaction behavior, not recognize a customer ID, project UUID, location, person, or narrative to manufacture a
result.

## Preview and diagnostics

Preview status distinguishes source loading, build success, runtime readiness, and runtime errors. Diagnostics are
revision-bound so an old iframe cannot report stale output as evidence for a newer source revision.

Before publishing an application, test empty states, loading, failed SDK calls, narrow panes, keyboard focus, operation
conflicts, and the complete action lifecycle.

## Build an operational application

Before starting, identify one operational object type, its useful relationships, its valid next operations, and the
project role that should perform them. If the workflow has no governed write, prove that a read-only application is
actually the intended product rather than a dashboard standing in for unfinished operations.

1. Create an **App Workspace** in the project and open its source editor and preview.
2. Use `listOperationalObjects` to load the bounded work queue. Follow `hasMore` and `nextOffset`; a page-size limit is
   not a complete-result guarantee.
3. Render linked world objects from the returned relationship context instead of issuing one entity request per row.
4. Load deeper evidence or history only for the selected object. Use `getAssetUpstreamEvidence` for the visible source
   chain.
5. Read the operation types available to the selected object and show only valid actions for its current state.
6. Call `applyOperation` with the stable operation name, target entity ID, and declared parameters. Do not pass a
   project ID, caller identity, or invented approval result; the host supplies trusted context.
7. Refresh after success. If the run is pending approval, show that state; the App Workspace host opens its governed
   approval dialog immediately and keeps the approvals control available over the preview. Refresh the object after
   the operator approves and executes instead of pretending it changed when the request was only created. An app that
   presents its own per-case decision card passes `approval: "app"` and decides with `approveOperationRun` or
   `rejectOperationRun`; see [In-app approvals](../app-workspaces.md#in-app-approvals).

```tsx
import { applyOperation, listOperationTypes } from "@lodge/sdk";

const actions = await listOperationTypes({targetEntityType: "delivery_exception"});
const result = await applyOperation("resolve_exception", {
  targetEntityId: selectedExceptionId,
  parameters: {},
});
```

The expected result is a project-owned revision that builds without diagnostics, renders inside a narrow split pane,
reads only the captured project, and performs writes through operation runs visible in the object's history.

## Common failures

| Symptom | Cause | Response |
| --- | --- | --- |
| Preview is blank | Build diagnostic, zero-sized frame, or runtime exception | Read the revision-bound diagnostic and console; confirm the app root has real dimensions |
| Queue stops at 200 rows | Only the first bounded page was read | Continue through `nextOffset` until `hasMore` is false |
| Action returns a conflict | Another open run or state transition already exists | Refresh the object and present the existing run; do not submit duplicates blindly |
| SDK call returns not found | The ID belongs outside the captured project or is no longer visible | Remove stale client state and reload from a scoped list |
| Browser storage fails | App previews have an opaque origin by design | Keep transient UI state in React and durable state in ontology objects |

See the complete [App Workspace SDK and runtime reference](../app-workspaces.md).
