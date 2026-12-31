import assert from "node:assert/strict";
import test from "node:test";

import { configureAppSdk } from "../dist/index.js";

/** A project of `count` records that refuses what Lodge refuses. */
function project(count) {
  const asked = [];
  const sdk = configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: "project-1",
    fetch: async (raw) => {
      const query = new URL(raw).searchParams;
      asked.push(Object.fromEntries(query));
      const limit = Number(query.get("limit"));
      const whole = !query.has("fields") && query.get("view") !== "summary";
      if (whole && limit > 200)
        return Response.json({ detail: "limit above 200" }, { status: 422 });
      const start = Number(query.get("cursor") ?? query.get("offset") ?? 0);
      const end = Math.min(count, start + limit);
      return Response.json({
        items: Array.from({ length: end - start }, (_, i) => ({ id: `r${start + i}` })),
        requested_limit: limit,
        effective_limit: limit,
        has_more: end < count,
        next_cursor: end < count ? String(end) : null,
        total: query.has("include_total") ? count : null,
      });
    },
  });
  return { sdk, asked };
}

test("a type with no fields to name reads like any other", async () => {
  const { sdk, asked } = project(4);
  const page = await sdk.listEntities({ entityType: "pen", fields: [], limit: 1000 });
  assert.equal(page.items.length, 4);
  assert.equal(page.hasMore, false);
  assert.equal(asked.length, 1);
});

test("a large page of whole records holds every record asked for, once", async () => {
  const { sdk, asked } = project(1234);
  const first = await sdk.listEntities({ limit: 500, includeTotal: true });
  assert.deepEqual(first.items.map((r) => r.id), Array.from({ length: 500 }, (_, i) => `r${i}`));
  assert.deepEqual(asked.map((q) => q.limit), ["200", "200", "100"]);
  assert.equal(first.total, 1234);
  assert.equal(first.effectiveLimit, 500);
  assert.equal(first.nextOffset, 500);

  const ids = [];
  for (let offset = 0; offset !== null; ) {
    const page = await sdk.listEntities({ limit: 1000, offset });
    ids.push(...page.items.map((r) => r.id));
    offset = page.nextOffset;
  }
  assert.equal(new Set(ids).size, 1234);
  assert.equal(ids.length, 1234);
});

test("named fields and summaries still travel in one request", async () => {
  const { sdk, asked } = project(900);
  await sdk.listEntities({ fields: ["name"], limit: 1000 });
  await sdk.listEntities({ view: "summary", limit: 1000 });
  assert.equal(asked.length, 2);
});

test("a page larger than Lodge accepts is still refused", async () => {
  const { sdk } = project(4);
  await assert.rejects(sdk.listEntities({ limit: 20_000 }));
});
