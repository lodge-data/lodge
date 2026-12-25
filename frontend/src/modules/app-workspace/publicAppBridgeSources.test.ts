import { describe, expect, it, vi } from "vitest";
import { createPublicAppDispatcher } from "./publicAppBridge";

const TOKEN = `exapp_${"a".repeat(48)}`;
const SOURCE = "11111111-2222-4333-8444-555555555555";
const NIL = "00000000-0000-0000-0000-000000000000";
const ROUTES = [
  { method: "GET", path: "/ontology/entities/page", source_path: "/ontology/entities/page" },
  { method: "GET", path: "/network/graph/binary", source_path: "/network/graph/binary" },
  {
    method: "GET",
    path: "/ontology/effective",
    source_path: "/projects/{project_id}/ontology/effective",
  },
  {
    method: "GET",
    path: "/network/basemap/{style}/config",
    source_path: "/network/basemap/{project_id}/{style}/config",
  },
  {
    method: "GET",
    path: "/assets/entity/{asset_id}/avatar",
    source_path: "/assets/entity/{asset_id}/avatar",
  },
  { method: "POST", path: "/network/geo/tracks", source_path: "/network/geo/tracks" },
  { method: "GET", path: "/network/geo/tracks", source_path: "/network/geo/tracks" },
];

function setup() {
  const fetchImpl = vi.fn(async () => Response.json({ items: [] }));
  const dispatch = createPublicAppDispatcher({
    token: TOKEN,
    routes: ROUTES,
    visitorId: "visitor0123456789",
    fetchImpl: fetchImpl as unknown as typeof fetch,
  });
  const signal = new AbortController().signal;
  const call = (method: string, args: unknown) =>
    dispatch({ type: "rpc", id: 1, method, args }, signal);
  const lastProject = () => {
    const [url] = fetchImpl.mock.calls.at(-1) as unknown as [string];
    return new URL(url, "https://lodge.test").searchParams.get("project_id");
  };
  const lastRequest = () => {
    const [url, init] = fetchImpl.mock.calls.at(-1) as unknown as [string, RequestInit];
    return { url: new URL(url, "https://lodge.test"), init };
  };
  return { call, lastProject, lastRequest };
}

describe("public app bridge source projects", () => {
  it("sends a named source project on reads and byte reads", async () => {
    const { call, lastProject } = setup();
    await call("api", {
      method: "GET",
      path: "/ontology/entities/page",
      query: { project_id: SOURCE, limit: 5 },
    });
    expect(lastProject()).toBe(SOURCE);
    await call("apiBinary", { path: "/network/graph/binary", query: { project_id: SOURCE } });
    expect(lastProject()).toBe(SOURCE);
  });

  it("drops anything that is not a project id, so the app's own project is read", async () => {
    const { call, lastProject } = setup();
    for (const named of ["current", "not-a-project", 7, null]) {
      await call("api", {
        method: "GET",
        path: "/ontology/entities/page",
        query: { project_id: named },
      });
      expect(lastProject()).toBeNull();
    }
  });

  it("forwards a source project named in the path of a path-routed read", async () => {
    const { call, lastRequest } = setup();
    await call("api", { method: "GET", path: `/projects/${SOURCE}/ontology/effective` });
    const { url } = lastRequest();
    expect(url.pathname).toBe(`/api/public-apps/${TOKEN}/ontology/effective`);
    expect(url.searchParams.get("project_id")).toBe(SOURCE);
    await call("api", { method: "GET", path: "/projects/current/ontology/effective" });
    expect(lastRequest().url.searchParams.get("project_id")).toBeNull();
  });

  it("forwards a source project named in a basemap path and refuses nothing the server decides", async () => {
    const { call, lastRequest } = setup();
    await call("apiBinary", { path: `/network/basemap/${SOURCE}/streets/config` });
    const { url } = lastRequest();
    expect(url.pathname).toBe(`/api/public-apps/${TOKEN}/network/basemap/streets/config`);
    expect(url.searchParams.get("project_id")).toBe(SOURCE);
    // Any project id is forwarded; the server answers 404 for one the app does not read.
    const stranger = "99999999-2222-4333-8444-555555555555";
    await call("apiBinary", { path: "/assets/entity/aaaaaaaa-2222-4333-8444-555555555555/avatar", query: { project_id: stranger } });
    expect(lastRequest().url.searchParams.get("project_id")).toBe(stranger);
  });

  it("keeps a source project in a POST body and in its cacheable query form", async () => {
    const { call, lastRequest } = setup();
    await call("api", {
      method: "POST",
      path: "/network/geo/tracks",
      body: { project_id: SOURCE, entity_ids: [] },
    });
    // A read-only POST travels as a GET whose base64url body keeps the project.
    const { url } = lastRequest();
    const sent = JSON.parse(atob(url.searchParams.get("q")!.replace(/-/g, "+").replace(/_/g, "/")));
    expect(sent.project_id).toBe(SOURCE);
  });

  it("turns the current-project placeholder in a body into the placeholder id", async () => {
    const { call, lastRequest } = setup();
    for (const named of ["current", NIL, "nonsense"]) {
      await call("api", {
        method: "POST",
        path: "/network/geo/tracks",
        body: { project_id: named },
      });
      const q = lastRequest().url.searchParams.get("q")!;
      const sent = JSON.parse(atob(q.replace(/-/g, "+").replace(/_/g, "/")));
      expect(sent.project_id).toBe(NIL);
    }
  });
});

describe("public app bridge viewer source projects", () => {
  it("reports the source projects the app was approved to read", async () => {
    const fetchImpl = vi.fn(async () =>
      Response.json({ signed_in: false, tiles: {}, source_project_ids: [SOURCE] }),
    );
    const dispatch = createPublicAppDispatcher({
      token: TOKEN,
      routes: ROUTES,
      visitorId: "visitor0123456789",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    const viewer = (await dispatch(
      { type: "rpc", id: 1, method: "viewer", args: {} },
      new AbortController().signal,
    )) as { sourceProjectIds: string[] };
    expect(viewer.sourceProjectIds).toEqual([SOURCE]);
  });
});
