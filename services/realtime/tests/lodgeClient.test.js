import assert from "node:assert/strict";
import test from "node:test";

import { LodgeRealtimeClient } from "../src/lodgeClient.js";

test("client posts JSON to Lodge internal endpoints", async () => {
  const requests = [];
  const client = new LodgeRealtimeClient({
    apiBaseUrl: "http://api:8000",
    fetchImpl: async (url, options) => {
      requests.push({ url, options });
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    },
  });

  const payload = await client.authenticate("token");

  assert.deepEqual(payload, { ok: true });
  assert.equal(requests[0].url, "http://api:8000/api/internal/realtime/authenticate");
  assert.equal(requests[0].options.method, "POST");
  assert.deepEqual(JSON.parse(requests[0].options.body), { token: "token" });
});

test("client surfaces API error details", async () => {
  const client = new LodgeRealtimeClient({
    apiBaseUrl: "http://api:8000",
    fetchImpl: async () =>
      new Response(JSON.stringify({ detail: "Write token required" }), { status: 403 }),
  });

  await assert.rejects(client.loadDocument("collab-id", "token"), (error) => {
    assert.match(error.message, /Write token required/);
    assert.equal(error.status, 403);
    return true;
  });
});
