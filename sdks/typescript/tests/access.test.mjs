import assert from "node:assert/strict";
import test from "node:test";
import { createClient } from "../dist/client.js";
import { AccessRequestError } from "../dist/access.js";

const PROJECT = "00000000-0000-4000-8000-000000000001";
const CHANGE = "00000000-0000-4000-8000-000000000002";
const RECORD = "00000000-0000-4000-8000-000000000003";
const JOB = "00000000-0000-4000-8000-000000000004";

function recordingClient(respond) {
  const calls = [];
  const client = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: async (url, init) => {
      const parsed = new URL(url);
      calls.push({
        method: init.method,
        path: parsed.pathname,
        query: parsed.search,
        body: init.body && JSON.parse(init.body),
      });
      return new Response(JSON.stringify(respond(parsed.pathname, calls.length)), {
        headers: { "Content-Type": "application/json" },
      });
    },
  });
  return { calls, access: client.access(PROJECT) };
}

test("access reads, drafts and checks through the project's admin access routes", async () => {
  const { calls, access } = recordingClient(() => ({ id: CHANGE, status: "pending" }));
  const draft = {
    title: "Coaches see who they manage",
    operations: [{ op: "create_key", dimension_id: CHANGE, value: "everyone" }],
    idempotency_key: "run-1",
  };

  await access.getSetup();
  await access.validateChange(draft);
  await access.draftChange(draft);
  await access.listChanges({ status: "pending", limit: 10 });
  await access.getChange(CHANGE);
  await access.explainChangeForPerson(CHANGE, "user", "u-1", { limit: 5 });
  await access.explainChangeForRecord(CHANGE, RECORD);

  const base = `/api/admin/access/projects/${PROJECT}`;
  assert.deepEqual(
    calls.map((call) => [call.method, call.path]),
    [
      ["GET", `${base}/setup`],
      ["POST", `${base}/change-sets/validate`],
      ["POST", `${base}/change-sets`],
      ["GET", `${base}/change-sets`],
      ["GET", `${base}/change-sets/${CHANGE}`],
      ["GET", `${base}/change-sets/${CHANGE}/people/user/u-1`],
      ["GET", `${base}/change-sets/${CHANGE}/records/${RECORD}`],
    ],
  );
  assert.deepEqual(calls[2].body, draft);
  assert.match(calls[3].query, /status=pending/);
  assert.match(calls[5].query, /limit=5/);
});

test("whoSeesWhat starts a live read and waits for it to finish", async () => {
  const { calls, access } = recordingClient((path, count) =>
    path.endsWith("/who-sees-what")
      ? { job_id: JOB }
      : { job_id: JOB, status: count < 3 ? "running" : "succeeded", error: null, result: {} },
  );

  const job = await access.whoSeesWhat({ changeSetId: CHANGE }, { pollMs: 1 });

  assert.equal(job.status, "succeeded");
  assert.deepEqual(calls[0].body, { view: "summary", change_set_id: CHANGE });
  assert.equal(calls.length, 3);
});

test("access refuses malformed identifiers before sending a request", async () => {
  const { calls, access } = recordingClient(() => ({}));

  assert.throws(() => access.getChange("not-a-uuid"), AccessRequestError);
  assert.equal(calls.length, 0);
});
