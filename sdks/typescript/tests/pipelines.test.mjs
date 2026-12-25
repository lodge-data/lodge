import assert from "node:assert/strict";
import test from "node:test";
import { createAppSdk } from "../dist/app.js";
const PROJECT = "00000000-0000-4000-8000-000000000001";
const DEFINITION = "00000000-0000-4000-8000-000000000002";
const RUN = "00000000-0000-4000-8000-000000000003";
test("portable apps use scoped run/progress/cancel and promotion routes", async () => {
  const calls = [];
  const sdk = createAppSdk({
    projectId: PROJECT,
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: async (url, init) => {
      calls.push({
        path: new URL(url).pathname,
        method: init.method,
        query: new URL(url).search,
        body: init.body && JSON.parse(init.body),
      });
      return new Response(JSON.stringify({ id: RUN, status: "pending" }), {
        headers: { "Content-Type": "application/json" },
      });
    },
  });
  await sdk.listPipelineTriggers();
  await sdk.startPipelineRun(
    DEFINITION,
    "submit",
    { reference: "sample" },
    { eventId: "stable-event" },
  );
  await sdk.getPipelineRun(RUN);
  await sdk.cancelPipelineRun(RUN);
  await sdk.promoteFile(RUN);
  assert.deepEqual(
    calls.map((c) => [c.method, c.path]),
    [
      ["GET", `/api/projects/${PROJECT}/pipeline-triggers`],
      [
        "POST",
        `/api/projects/${PROJECT}/pipeline-triggers/${DEFINITION}/submit/runs`,
      ],
      ["GET", `/api/projects/${PROJECT}/pipeline-runs/${RUN}`],
      ["POST", `/api/projects/${PROJECT}/pipeline-runs/${RUN}/cancel`],
      ["POST", `/api/projects/${PROJECT}/files/${RUN}/promote`],
    ],
  );
  assert.deepEqual(calls[1].body, {
    payload: { reference: "sample" },
    event_id: "stable-event",
  });
  assert.equal(calls[4].query, "?defer_processing=true");
  assert.throws(
    () => sdk.startPipelineRun("outside/project", "submit", {}),
    /UUID/,
  );
  assert.throws(() => sdk.getPipelineRun("outside/project"), /UUID/);
  assert.throws(
    () => sdk.startPipelineRun(DEFINITION, "submit", {}, { unexpected: true }),
    /Unknown startPipelineRun option/,
  );
});
