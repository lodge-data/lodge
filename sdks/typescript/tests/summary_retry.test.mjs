import assert from "node:assert/strict";
import test from "node:test";

import { createClient } from "../dist/client.js";
import { ApiError } from "../dist/errors.js";
import { createOntologyReads } from "../dist/ontology.js";

const PROJECT = "00000000-0000-4000-8000-000000000001";
const SUMMARY = {
  entityType: "person",
  propertyNames: ["gp"],
  fields: [],
  historySummary: {
    start: "2020-01-01T00:00:00Z",
    end: "2022-01-01T00:00:00Z",
    anchorProperty: "gp",
    projection: { measures: ["entity_count"] },
  },
};
const OK = {
  as_of: "2022-01-01T00:00:00Z",
  items: [],
  summaries_complete: true,
  summary_index: { measures: { entity_count: 2 }, windows: [], available_windows: [] },
};

function warming() {
  return new ApiError(
    503,
    "POST /ontology/entities/timeseries-snapshot/batch -> 503",
    {
      detail: {
        code: "summary_projection_warming",
        message: "Summary projection is warming.",
        retry_after_seconds: 5,
      },
    },
    "5",
  );
}

function reads(post, retry = {}) {
  const sleeps = [];
  const api = createOntologyReads({ get: async () => ({}), post }, PROJECT, {
    summaryRetry: {
      sleep: async (ms) => {
        sleeps.push(ms);
      },
      ...retry,
    },
  });
  return { api, sleeps };
}

test("ApiError exposes the status, the server's code and its retry hint", () => {
  const error = warming();
  assert.equal(error.status, 503);
  assert.equal(error.code, "summary_projection_warming");
  assert.equal(error.retryAfterMs, 5000);
});

test("ApiError falls back to the body's retry hint without a Retry-After header", () => {
  const error = new ApiError(503, "x", { detail: { code: "c", retry_after_seconds: 2 } });
  assert.equal(error.retryAfterMs, 2000);
  assert.equal(new ApiError(404, "x", { detail: "missing" }).code, undefined);
  assert.equal(new ApiError(404, "x", null).retryAfterMs, undefined);
});

test("the HTTP client surfaces Retry-After and the structured code on ApiError (not retried: 409)", async () => {
  const client = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: async () =>
      new Response(
        JSON.stringify({ detail: { code: "summary_projection_warming", message: "m" } }),
        { status: 409, headers: { "content-type": "application/json", "retry-after": "7" } },
      ),
  });
  await assert.rejects(
    client.ontology(PROJECT).queryEntitiesTimeSeriesSummary({
      ...SUMMARY,
      historySummary: { ...SUMMARY.historySummary },
    }),
    (error) =>
      error instanceof ApiError &&
      error.status === 409 &&
      error.code === "summary_projection_warming" &&
      error.retryAfterMs === 7000,
  );
});

test("a warming projection is retried transparently, honoring the server's hint", async () => {
  let calls = 0;
  const { api, sleeps } = reads(async () => {
    calls += 1;
    if (calls < 3) throw warming();
    return OK;
  });

  const result = await api.queryEntitiesTimeSeriesSummary(SUMMARY);

  assert.equal(calls, 3);
  assert.deepEqual(sleeps, [5000, 5000]);
  assert.deepEqual(result.summaryIndex.measures, { entity_count: 2 });
});

test("a host-bridge error carrying status, code and details is retried the same way", async () => {
  let calls = 0;
  const { api, sleeps } = reads(async () => {
    calls += 1;
    if (calls === 1) {
      const error = new Error("Summary projection is warming.");
      error.status = 503;
      error.code = "summary_projection_warming";
      error.details = { retry_after_seconds: 3 };
      throw error;
    }
    return OK;
  });

  await api.queryEntitiesTimeSeriesSummary(SUMMARY);

  assert.equal(calls, 2);
  assert.deepEqual(sleeps, [3000]);
});

test("without a hint the backoff doubles up to its ceiling", async () => {
  let calls = 0;
  const { api, sleeps } = reads(async () => {
    calls += 1;
    if (calls < 6) {
      const error = new Error("busy");
      error.status = 503;
      throw error;
    }
    return OK;
  });

  await api.queryEntitiesTimeSeriesSummary(SUMMARY);

  assert.deepEqual(sleeps, [1000, 2000, 4000, 8000, 10000]);
});

test("a refusal that is not retryable is thrown immediately", async () => {
  let calls = 0;
  const { api, sleeps } = reads(async () => {
    calls += 1;
    throw new ApiError(403, "forbidden", { detail: "no" });
  });

  await assert.rejects(api.queryEntitiesTimeSeriesSummary(SUMMARY), (error) => error.status === 403);
  assert.equal(calls, 1);
  assert.deepEqual(sleeps, []);
});

test("an unavailable projection is not retried, including host-bridge errors", async () => {
  for (const shape of ["api", "bridge", "details"]) {
    let calls = 0;
    let slept = false;
    const { api } = reads(
      async () => {
        calls += 1;
        if (shape === "api") {
          throw new ApiError(503, "unavailable", { detail: { code: "summary_projection_unavailable" } });
        }
        const error = new Error("unavailable");
        error.status = 503;
        if (shape === "bridge") error.code = "summary_projection_unavailable";
        else error.details = { code: "summary_projection_unavailable" };
        throw error;
      },
      {
        sleep: async () => {
          slept = true;
          throw new Error("unexpected summary retry");
        },
      },
    );

    await assert.rejects(
      api.queryEntitiesTimeSeriesSummary(SUMMARY),
      error => (error.code ?? error.details?.code) === "summary_projection_unavailable",
    );
    assert.equal(calls, 1);
    assert.equal(slept, false);
  }
});

test("the original error is thrown once the retry budget is spent", async () => {
  let clock = 0;
  let calls = 0;
  const { api } = reads(
    async () => {
      calls += 1;
      throw warming();
    },
    {
      budgetMs: 12_000,
      now: () => clock,
      sleep: async (ms) => {
        clock += ms;
      },
    },
  );

  await assert.rejects(
    api.queryEntitiesTimeSeriesSummary(SUMMARY),
    (error) => error.code === "summary_projection_warming",
  );
  assert.equal(calls, 3);
});

test("a read waiting out a warm-up does not hold a summary slot", async () => {
  const waiting = [];
  const releases = [];
  let calls = 0;
  const { api } = reads(
    async () => {
      calls += 1;
      if (calls <= 3) throw warming();
      return OK;
    },
    {
      sleep: (ms) => new Promise((resolve) => (waiting.push(ms), releases.push(resolve))),
    },
  );

  // Three concurrent reads all fail once and sleep. With the slot held while
  // sleeping, only two could ever have started; all three must reach sleep.
  const pending = [1, 2, 3].map(() => api.queryEntitiesTimeSeriesSummary(SUMMARY));
  while (waiting.length < 3) await new Promise((resolve) => setImmediate(resolve));
  releases.forEach((release) => release());
  await Promise.all(pending);
  assert.equal(calls, 6);
});
