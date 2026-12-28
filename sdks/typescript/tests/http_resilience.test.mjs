import assert from "node:assert/strict";
import test from "node:test";

import { createClient, request } from "../dist/client.js";
import { retryDelayMs } from "../dist/http_resilience.js";

const WORKSPACE = "00000000-0000-4000-8000-000000000002";

function client(fetch, options = {}) {
  return createClient({
    baseUrl: "https://lodge.test",
    apiKey: "exk_x",
    fetch,
    ...options,
  });
}

test("a repeated read revalidates with If-None-Match and reuses the body", async () => {
  const seen = [];
  const fetch = async (_url, init) => {
    const tag = init.headers["If-None-Match"];
    seen.push(tag ?? null);
    if (tag === '"v1"') {
      return new Response(null, { status: 304, headers: { ETag: '"v1"' } });
    }
    return Response.json({ items: [{ id: "a" }] }, { headers: { ETag: '"v1"' } });
  };
  const c = client(fetch);
  const first = await c.getAppWorkspace(WORKSPACE);
  const second = await c.getAppWorkspace(WORKSPACE);
  assert.deepEqual(first, { items: [{ id: "a" }] });
  assert.deepEqual(second, first);
  assert.deepEqual(seen, [null, '"v1"']);
});

test("revalidation can be turned off", async () => {
  const seen = [];
  const fetch = async (_url, init) => {
    seen.push(init.headers["If-None-Match"] ?? null);
    return Response.json({}, { headers: { ETag: '"v1"' } });
  };
  const c = client(fetch, { etagCacheSize: 0 });
  await c.getAppWorkspace(WORKSPACE);
  await c.getAppWorkspace(WORKSPACE);
  assert.deepEqual(seen, [null, null]);
});

test("a refusal naming Retry-After is retried, a bounded number of times", async () => {
  let calls = 0;
  const flaky = async () => {
    calls += 1;
    if (calls < 3) {
      return Response.json(
        { detail: "busy" },
        { status: 429, headers: { "Retry-After": "0" } },
      );
    }
    return Response.json({ ok: true });
  };
  assert.deepEqual(await client(flaky).getAppWorkspace(WORKSPACE), { ok: true });
  assert.equal(calls, 3);

  calls = 0;
  const always = async () => {
    calls += 1;
    return Response.json(
      { detail: "busy" },
      { status: 503, headers: { "Retry-After": "0" } },
    );
  };
  await assert.rejects(
    client(always, { retry: { maxRetries: 2 } }).getAppWorkspace(WORKSPACE),
    (error) => error.status === 503,
  );
  assert.equal(calls, 3);
});

test("a refusal without Retry-After is not retried", async () => {
  let calls = 0;
  const fetch = async () => {
    calls += 1;
    return Response.json({ detail: { code: "allowance_exhausted" } }, { status: 429 });
  };
  await assert.rejects(client(fetch).getAppWorkspace(WORKSPACE));
  assert.equal(calls, 1);
});

test("retry delays honour the hint, add bounded jitter and stop at the policy", () => {
  const policy = { maxRetries: 2, maxDelayMs: 5000 };
  assert.equal(retryDelayMs(policy, "1", 1, () => 0), 1000);
  assert.equal(retryDelayMs(policy, "1", 1, () => 1), 1500);
  assert.equal(retryDelayMs(policy, "60", 2, () => 0), 5000);
  assert.equal(retryDelayMs(policy, "1", 3, () => 0), null);
  assert.equal(retryDelayMs(policy, null, 1, () => 0), null);
  assert.equal(retryDelayMs(policy, "soon", 1, () => 0), null);
});

const PROJECT = "00000000-0000-4000-8000-000000000003";
const TYPE = "00000000-0000-4000-8000-000000000004";
const TARGET = "00000000-0000-4000-8000-000000000005";

function busy503() {
  return Response.json(
    { detail: "request budget" },
    { status: 503, headers: { "Retry-After": "0" } },
  );
}

test("a POST write is not repeated after a 503 without an Idempotency-Key", async () => {
  const posts = [];
  const fetch = async (url, init) => {
    if (init.method === "GET") return Response.json([{ id: TYPE, name: "visit", status: "active" }]);
    posts.push(url);
    return busy503();
  };
  await assert.rejects(
    client(fetch).operations(PROJECT).applyOperation("visit", { targetEntityId: TARGET }),
    (error) => error.status === 503,
  );
  assert.equal(posts.length, 1);
});

test("a keyed POST write is retried after a 503 and carries its key", async () => {
  const keys = [];
  const fetch = async (_url, init) => {
    if (init.method === "GET") return Response.json([{ id: TYPE, name: "visit", status: "active" }]);
    keys.push(init.headers["Idempotency-Key"]);
    if (keys.length < 2) return busy503();
    return Response.json({ id: "run-1", status: "succeeded" }, { status: 201 });
  };
  const run = await client(fetch)
    .operations(PROJECT)
    .applyOperation("visit", { targetEntityId: TARGET, idempotencyKey: "visit-1" });
  assert.equal(run.status, "succeeded");
  assert.deepEqual(keys, ["visit-1", "visit-1"]);
});

test("a keyed apply that comes back approved is not executed again", async () => {
  const posts = [];
  const fetch = async (url, init) => {
    if (init.method === "GET") return Response.json([{ id: TYPE, name: "visit", status: "active" }]);
    posts.push(new URL(url).pathname);
    return Response.json({ id: "run-1", status: "approved" }, { status: 201 });
  };
  const run = await client(fetch)
    .operations(PROJECT)
    .applyOperation("visit", { targetEntityId: TARGET, idempotencyKey: "visit-1" });
  assert.equal(run.status, "approved");
  assert.deepEqual(posts, ["/api/ontology/operation-runs"]);
});

test("an invalid idempotency key is refused before any request", async () => {
  let calls = 0;
  const fetch = async () => {
    calls += 1;
    return Response.json([]);
  };
  await assert.rejects(
    client(fetch)
      .operations(PROJECT)
      .applyOperation("visit", { targetEntityId: TARGET, idempotencyKey: "has space" }),
    /idempotencyKey must be/,
  );
  assert.equal(calls, 0);
});

test("a POST that only reads is still retried after a 503", async () => {
  let calls = 0;
  const fetch = async () => {
    calls += 1;
    if (calls < 2) return busy503();
    return Response.json({ refs: [], items: [] });
  };
  await client(fetch).ontology(PROJECT).getEntities([TARGET]);
  assert.equal(calls, 2);
});

test("a POST write is retried after a 429, which the server sends before any work", async () => {
  let posts = 0;
  const fetch = async (_url, init) => {
    if (init.method === "GET") return Response.json([{ id: TYPE, name: "visit", status: "active" }]);
    posts += 1;
    if (posts < 2) {
      return Response.json({ detail: "rate" }, { status: 429, headers: { "Retry-After": "0" } });
    }
    return Response.json({ id: "run-1", status: "succeeded" }, { status: 201 });
  };
  await client(fetch).operations(PROJECT).applyOperation("visit", { targetEntityId: TARGET });
  assert.equal(posts, 2);
});

test("the default timeout outlasts the gateway's 60 seconds", () => {
  assert.equal(client(async () => Response.json({})).ctx.timeoutMs, 65_000);
});

test("a transform saved with a problem warns the author", async () => {
  const body = { id: "t-1", warnings: ["SOURCES WILL NOT BE TRACEABLE"] };
  const { ctx } = client(async () => Response.json(body, { status: 201 }));
  const seen = [];
  const original = console.warn;
  console.warn = (message) => seen.push(message);
  try {
    assert.deepEqual(await request(ctx, { method: "POST", path: "/api/transforms", body: {} }), body);
  } finally {
    console.warn = original;
  }
  assert.deepEqual(seen, ["[lodge] SOURCES WILL NOT BE TRACEABLE"]);
});
