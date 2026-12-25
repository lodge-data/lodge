import assert from "node:assert/strict";
import test from "node:test";

import {
  capabilities,
  configureAppSdk,
  createClient,
  getEntityFacets,
  listEntities,
} from "../dist/index.js";

test("workspace named imports run unchanged over the external HTTP transport", async () => {
  const requests = [];
  const fetch = async (url, init) => {
    requests.push({ url, init });
    const path = new URL(url).pathname;
    const body = path.endsWith("/app-workspaces/capabilities")
      ? [{ name: "search" }]
      : { items: [], has_more: false, next_cursor: null, total: 0 };
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };

  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: "project-1",
    apiKey: "exk_test",
    projectBranchId: "branch-1",
    fetch,
  });

  const page = await listEntities({ entityType: "person", limit: 25 });
  const catalog = await capabilities();

  assert.deepEqual(page.items, []);
  assert.deepEqual(catalog, [{ name: "search" }]);
  assert.equal(
    requests[0].url,
    "https://lodge.example/api/ontology/entities/page?project_id=project-1&entity_type=person&limit=25",
  );
  assert.equal(requests[0].init.headers.Authorization, "Bearer exk_test");
  assert.equal(requests[0].init.headers["X-Lodge-Branch-Id"], "branch-1");
  assert.equal(
    requests[1].url,
    "https://lodge.example/api/app-workspaces/capabilities?project_id=project-1",
  );
});

test("binds browser-style fetch before storing it on the request context", async () => {
  let receiver;
  function browserStyleFetch() {
    receiver = this;
    if (this !== globalThis) throw new TypeError("Illegal invocation");
    return Promise.resolve(
      new Response(JSON.stringify({ items: [], has_more: false }), {
        headers: { "content-type": "application/json" },
      }),
    );
  }
  const sdk = configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: "project-1",
    fetch: browserStyleFetch,
  });

  await sdk.listEntities({ limit: 1 });
  assert.equal(receiver, globalThis);
});

test("downloads the complete workspace source tree for an external build", async () => {
  const workspaceId = "12345678-1234-4123-8123-123456789abc";
  const source = {
    id: workspaceId,
    project_id: "project-1",
    project_branch_id: null,
    name: "External app",
    description: null,
    source_files: { "src/main.tsx": "export default null" },
    source_directories: ["src"],
    dependencies: { react: "19.0.0" },
    revision: 7,
    created_by: null,
    created_at: "2026-09-15T00:00:00Z",
    updated_at: "2026-09-15T00:00:00Z",
    archived_at: null,
  };
  const client = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: async () =>
      new Response(JSON.stringify(source), {
        headers: { "content-type": "application/json" },
      }),
  });

  assert.deepEqual(await client.getAppWorkspace(workspaceId), source);
});

test("the package publishes the same subpath modules used by App Workspace", async () => {
  const ontology = await import("@lodge-labs/sdk/ontology");
  const operations = await import("@lodge-labs/sdk/operations");
  const assets = await import("@lodge-labs/sdk/assets");
  const network = await import("@lodge-labs/sdk/network");

  assert.equal(typeof ontology.createOntologyReads, "function");
  assert.equal(typeof operations.createOperations, "function");
  assert.equal(typeof assets.createAssetReads, "function");
  assert.equal(typeof network.createNetworkReads, "function");
});

test("facets can skip the observed-value aggregates for a counts-and-age read", async () => {
  const requests = [];
  const fetch = async (url) => {
    requests.push(url);
    return new Response(JSON.stringify({ entity_types: [], filterable_properties: [] }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  configureAppSdk({ baseUrl: "https://lodge.example", projectId: "project-1", apiKey: "exk_test", fetch });
  await getEntityFacets({ includeAll: true, includePropertyStats: false });
  assert.equal(
    requests[0],
    "https://lodge.example/api/ontology/entities/facets?project_id=project-1&include_all=true&include_property_stats=false",
  );
  await getEntityFacets({ includeAll: true, includeProperties: false });
  assert.equal(requests[1], "https://lodge.example/api/ontology/entities/facets?project_id=project-1&include_all=true&include_properties=false");
  assert.throws(() => getEntityFacets({ includeProperties: "no" }), /includeProperties/);
  // Option validation happens before any promise exists, so it throws.
  assert.throws(() => getEntityFacets({ includePropertyStats: "no" }), /includePropertyStats/);
});
