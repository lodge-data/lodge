---
title: AI and agents
description: Use project-scoped model reasoning, retrieval, and tools with citations, policy, and metering.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# AI and agents

Lodge agents combine a generative model with project search and governed tools. The model proposes reasoning and tool
calls; Lodge remains responsible for identity, authorization, source retrieval, operation validation, approval,
execution, and usage records.

<AnnotatedScreenshot
  src="/img/getting-started/tutorial-new-chat-prompt.png?v=0f6ec4c321d3"
  width={680}
  alt="A project chat asking the agent to build against uploaded data."
  caption="Chat plans and builds against the active project; the composer's permission mode governs every write."
  callouts={[]}
/>

## Evidence-backed answers

Search and retrieval return accessible project sources and locators. A useful answer separates source-supported facts
from model synthesis and retains citations a reviewer can open. Generated fluency is never evidence by itself.

### Checking citations

Agents check a citation before reporting it with the `verify_document_quote` tool. It takes a document, a page (or a
chunk index from search results) and the exact quote, and answers `verified` with the passage's location, or
`mismatch` with the pages where the quote does occur. A citation that does not verify should be corrected or dropped.

Operation runs check citations too. Any object in a run's parameters, including values an agent reports, that has a
`source_document_id` and a `quote` is treated as a citation, located by `page`, `chunk_index` or `chunk_id`:

```json
{"evidence": [{"source_document_id": "<document id>", "page": 4, "quote": "exact words from page 4"}]}
```

When the run is proposed, edited, or receives an agent's report, each citation is checked against the run's own
project documents and the outcome is recorded under `result.citation_verification`: one entry per citation with its
path in the parameters and a status of `verified`, `mismatch`, `page_not_found`, `chunk_not_found`,
`document_not_found` or `invalid_citation`, plus totals. A reviewer sees which citations hold before approving. The
check never blocks approval or execution.

The check runs only for a caller who may read document content in the project; otherwise each citation is recorded as
`not_verified` with reason `no_content_access`. Deleted and consent-revoked documents count as `document_not_found`.
The work is bounded because it runs inside the request: a run checks at most 100 distinct citations and one million
characters of document text, and each citation past that is recorded as `budget_exhausted`. A run does not search the
rest of the document on a mismatch; use the quote-check route or tool for that.

## Tool boundaries

Every tool executes with the current tenant, user, project, and branch context. Read tools verify asset capability.
Write tools use the same domain service and audit path as a human-triggered request. An agent cannot gain a permission
by naming an ID or constructing a URL.

## Agent work

Agents can research, summarize, compare, write project assets, create transforms or applications, and submit ontology
operations where enabled. Long-running jobs expose persisted status and cancellation rather than holding an HTTP
request open indefinitely.

## Model policy and usage

Deployments register supported model/provider combinations and credentials. Tenant overrides can pin an included
model. Usage records measured input and output tokens, model identity, provider, tenant, project, and request context
for reporting and enforcement.

Lodge Free is pinned to its included generative model for agent work and includes five million aggregate lifetime input and
output tokens. Requests fail before dispatch once known usage exhausts the allowance.

## Human review

Review citations and exact output before relying on a model-generated conclusion. Require approval for consequential
actions, and inspect operation history after execution. A model's statement that a tool succeeded does not replace the
tool result or persisted run state.

## Run an evidence-backed task

1. Open the target project and start a conversation from that project context.
2. State the decision you need, the time or source boundary, and the format of the answer. Name authoritative project
   assets when the task must stay within them.
3. Inspect proposed tool calls in approval mode. A search, table query, app edit, or operation must identify its real
   project capability before execution.
4. Open the answer's citations. Confirm each important factual claim resolves to the expected document passage,
   table row, or durable asset, not merely another generated summary.
5. For a write, inspect the created asset or operation result. For a queued task, wait for a terminal run state and
   review any failure before retrying.
6. Save or publish the result only after evidence and output have been reviewed at the level the decision requires.

An acceptable result names the selected model, keeps work in the active tenant and project, retains complete tool
output, provides inspectable citations for sourced claims, and exposes durable writes through ordinary asset or
operation history.

## Prompt pattern

```text
Using only the Suppliers and Delivery exceptions tables in this project,
identify critical exceptions where projected delay exceeds safety stock.
Return exception ID, supplier, facility, the two compared values, and a citation
to each source row. Do not change object state.
```

The final sentence separates analysis from action. To let the agent act, name the operation and approval behavior
explicitly instead of asking it to “fix” an ambiguous condition.

## Common failures

| Symptom | Meaning | Response |
| --- | --- | --- |
| No model configured | No enabled model satisfies deployment and tenant policy | Ask an administrator to configure the permitted model; do not switch providers silently |
| Token allowance exhausted | The tenant's metered aggregate reached its limit | Inspect usage; Lodge Free model capacity does not reset |
| Citation opens the wrong material | Retrieval or source binding is not good enough for the claim | Reject the answer and narrow the source set or repair provenance |
| Tool denied | The user lacks a capability or project policy rejects the action | Request the right role or choose an allowed workflow; do not retry with invented IDs |
| Run stalled or failed | The durable run did not complete | Inspect recorded phase and error, cancel if needed, then retry only when the failure is understood |

See [OpenAI model configuration](../llm-providers/openai.md), [model administration](../admin-panel/llm-models.md),
and [provenance and audit](../architecture-center/provenance-and-audit.md).
