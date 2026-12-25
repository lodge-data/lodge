import { afterEach, describe, expect, it, vi } from "vitest";

import {
  apiFetch,
  apiFetchCachedArrayBuffer,
  apiEnvironmentHeaders,
  getApiEnvironmentContext,
  refreshSession,
  setApiEnvironmentContext,
} from "./client";
import { fileContentUrl } from "./browserUrls";
import { READ_REQUEST_HEADER } from "./environmentContext";

afterEach(() => {
  setApiEnvironmentContext(null);
  vi.unstubAllGlobals();
});

describe("API environment context", () => {
  it.each([null, "branch-1"])(
    "carries the project tenant for branch %s",
    (environmentId) => {
      setApiEnvironmentContext({
        projectId: "project-1",
        tenantId: "tenant-1",
        environmentId,
      });
      const headers = apiEnvironmentHeaders();
      expect(headers.get("X-Tenant-Id")).toBe("tenant-1");
      expect(headers.get("X-Lodge-Project-Id")).toBe("project-1");
      expect(headers.get("X-Lodge-Branch-Id")).toBe(environmentId);
      expect(
        apiEnvironmentHeaders({ "X-Tenant-Id": "explicit-tenant" }).get(
          "X-Tenant-Id",
        ),
      ).toBe("explicit-tenant");
      if (!environmentId)
        expect(fileContentUrl("project-1", "file-1")).not.toContain(
          "branch_id",
        );
      setApiEnvironmentContext(null);
      expect(apiEnvironmentHeaders().has("X-Tenant-Id")).toBe(false);
    },
  );
  it("never merges concurrent reads for different organizations", async () => {
    const fetchMock = vi.fn((_url: string, init?: RequestInit) => {
      const tenant = new Headers(init?.headers).get("X-Tenant-Id") ?? "none";
      return Promise.resolve(
        new Response(JSON.stringify({ tenant }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const [unscoped, scoped, again] = await Promise.all([
      apiFetch<{ tenant: string }>("/groups"),
      apiFetch<{ tenant: string }>("/groups", {
        headers: { "X-Tenant-Id": "tenant-b" },
      }),
      apiFetch<{ tenant: string }>("/groups", {
        headers: { "X-Tenant-Id": "tenant-b" },
      }),
    ]);

    expect(unscoped.tenant).toBe("none");
    expect(scoped.tenant).toBe("tenant-b");
    expect(again.tenant).toBe("tenant-b");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
  it("adds the selected project branch to requests", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    setApiEnvironmentContext({
      projectId: "project-1",
      environmentId: "branch-1",
    });

    await apiFetch<{ ok: boolean }>("/example");

    const request = fetchMock.mock.calls[0];
    const headers = request[1]?.headers as Headers;
    expect(headers.get("X-Lodge-Project-Id")).toBe("project-1");
    expect(headers.get("X-Lodge-Branch-Id")).toBe("branch-1");
    expect(getApiEnvironmentContext()).toEqual({
      projectId: "project-1",
      environmentId: "branch-1",
    });
  });

  it("reads another project's Main without the selected branch", () => {
    const home = "6f1c2f0e-0000-4000-8000-00000000000a";
    const other = "6f1c2f0e-0000-4000-8000-00000000000b";
    setApiEnvironmentContext({ projectId: home, environmentId: "branch-1" });
    const branchFor = (path: string) =>
      apiEnvironmentHeaders(undefined, path).get("X-Lodge-Branch-Id");

    expect(branchFor(`/projects/${home}/ontology/tabular/mappings`)).toBe(
      "branch-1",
    );
    expect(branchFor(`/admin/entity-types?project_id=${home.toUpperCase()}`)).toBe(
      "branch-1",
    );
    expect(branchFor("/projects/deletions")).toBe("branch-1");
    expect(branchFor("/projects")).toBe("branch-1");
    expect(branchFor(`/projects/${other}/ontology/tabular/mappings`)).toBeNull();
    expect(branchFor(`/admin/entity-types?project_id=${other}`)).toBeNull();
    // A write keeps the branch, so the server refuses it instead of writing
    // the other project's Main.
    for (const method of ["POST", "patch", "DELETE"]) {
      expect(
        apiEnvironmentHeaders(
          undefined,
          `/projects/${other}/ontology/tabular/mappings`,
          method,
        ).get("X-Lodge-Branch-Id"),
      ).toBe("branch-1");
    }
    expect(
      apiEnvironmentHeaders(undefined, `/projects/${other}/x`).get(
        "X-Lodge-Project-Id",
      ),
    ).toBe(home);
  });

  it("reads another project's Main for a declared POST read, without sending the marker", async () => {
    const home = "6f1c2f0e-0000-4000-8000-00000000000a";
    const other = "6f1c2f0e-0000-4000-8000-00000000000b";
    const fetchMock = vi.fn().mockImplementation(
      async () =>
        new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);
    setApiEnvironmentContext({ projectId: home, environmentId: "branch-1" });

    await apiFetch(`/ontology/entities/page?project_id=${other}`, {
      method: "POST",
      headers: { [READ_REQUEST_HEADER]: "1" },
      body: "{}",
    });
    // The same POST, undeclared, is a write: it keeps the branch.
    await apiFetch(`/ontology/entities/page?project_id=${other}`, {
      method: "POST",
      body: "{}",
    });
    // A declared read of this project stays on its branch.
    await apiFetch(`/ontology/entities/page?project_id=${home}`, {
      method: "POST",
      headers: { [READ_REQUEST_HEADER]: "1" },
      body: "{}",
    });

    const sent = fetchMock.mock.calls.map(([, init]) => init?.headers as Headers);
    expect(sent[0].has("X-Lodge-Branch-Id")).toBe(false);
    expect(sent[0].has(READ_REQUEST_HEADER)).toBe(false);
    expect(sent[0].get("X-Lodge-Project-Id")).toBe(home);
    expect(sent[1].get("X-Lodge-Branch-Id")).toBe("branch-1");
    expect(sent[2].get("X-Lodge-Branch-Id")).toBe("branch-1");
    expect(sent[2].has(READ_REQUEST_HEADER)).toBe(false);
  });

  it("finds the addressed project in prefixed and basemap paths", () => {
    const home = "6f1c2f0e-0000-4000-8000-00000000000a";
    const other = "6f1c2f0e-0000-4000-8000-00000000000b";
    setApiEnvironmentContext({ projectId: home, environmentId: "branch-1" });
    const branchFor = (path: string) =>
      apiEnvironmentHeaders(undefined, path, "GET").get("X-Lodge-Branch-Id");

    expect(branchFor(`/realtime/projects/${other}/operational-map/events`)).toBeNull();
    expect(branchFor(`/network//projects/${other}/graph`)).toBeNull();
    expect(branchFor(`/network/basemap/${other}/streets/config`)).toBeNull();
    expect(branchFor(`/realtime/projects/${home}/operational-map/events`)).toBe(
      "branch-1",
    );
    expect(branchFor(`/network/basemap/${home}/streets/config`)).toBe("branch-1");
  });

  it("removes branch headers after returning to live mode", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    setApiEnvironmentContext({
      projectId: "project-1",
      environmentId: "branch-1",
    });
    setApiEnvironmentContext(null);

    await apiFetch<{ ok: boolean }>("/example");

    const headers = fetchMock.mock.calls[0][1]?.headers as Headers;
    expect(headers.has("X-Lodge-Project-Id")).toBe(false);
    expect(headers.has("X-Lodge-Branch-Id")).toBe(false);
  });

  it("adds branch context to native file-content URLs", () => {
    setApiEnvironmentContext({
      projectId: "project-1",
      environmentId: "branch-1",
    });

    expect(fileContentUrl("project-1", "file-1")).toContain(
      "/projects/project-1/files/file-1/content?branch_id=branch-1",
    );
    expect(fileContentUrl("project-2", "file-1")).not.toContain("branch_id");
  });

  it("keeps cached binary responses isolated between Live and a branch", async () => {
    const cacheKeys: string[] = [];
    const cache = {
      match: vi.fn().mockResolvedValue(undefined),
      put: vi.fn().mockImplementation(async (request: Request) => {
        cacheKeys.push(request.url);
      }),
    };
    vi.stubGlobal("window", {
      location: { origin: "https://lodge.test" },
      caches: {},
    });
    vi.stubGlobal("caches", {
      open: vi.fn().mockResolvedValue(cache),
    });
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(new Response(new Uint8Array([1])))
        .mockResolvedValueOnce(new Response(new Uint8Array([2]))),
    );

    await apiFetchCachedArrayBuffer("/files/example");
    setApiEnvironmentContext({
      projectId: "project-1",
      environmentId: "branch-1",
    });
    await apiFetchCachedArrayBuffer("/files/example");
    await vi.waitFor(() => expect(cacheKeys).toHaveLength(2));

    expect(cacheKeys[0]).toContain("__lodge_cache_environment=live");
    expect(cacheKeys[1]).toContain("__lodge_cache_environment=branch-1");
  });

  it("names a bodyless failure by status when the response has no text", async () => {
    // HTTP/2 responses carry no status text; a proxy limit or a server error
    // page must still read as something in a toast.
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(new Response(null, { status: 500, statusText: "" })),
    );
    await expect(
      apiFetch("/assets/entity/x/avatar", { method: "POST" }),
    ).rejects.toMatchObject({
      status: 500,
      message: "Request failed (HTTP 500)",
    });
  });

  it("coalesces concurrent GETs with AbortSignals and only aborts upstream when all callers abort", async () => {
    let resolveFetch!: (response: Response) => void;
    let upstreamSignal: AbortSignal | null | undefined;
    const fetchMock = vi.fn((_url: string, init?: RequestInit) => {
      upstreamSignal = init?.signal;
      return new Promise<Response>((resolve, reject) => {
        resolveFetch = resolve;
        init?.signal?.addEventListener("abort", () => {
          reject(new DOMException("Aborted", "AbortError"));
        });
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const ac1 = new AbortController();
    const ac2 = new AbortController();
    const p1 = apiFetch<{ ok: boolean }>("/ontology/entities?project_id=p1", {
      signal: ac1.signal,
    });
    const p2 = apiFetch<{ ok: boolean }>("/ontology/entities?project_id=p1", {
      signal: ac2.signal,
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // One caller aborting rejects only that caller; upstream continues for ac2.
    ac1.abort();
    await expect(p1).rejects.toMatchObject({ name: "AbortError" });
    expect(upstreamSignal?.aborted).toBe(false);

    resolveFetch(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    await expect(p2).resolves.toEqual({ ok: true });

    // When all callers abort, the shared upstream fetch aborts too.
    const ac3 = new AbortController();
    const ac4 = new AbortController();
    const p3 = apiFetch<{ ok: boolean }>("/ontology/entities?project_id=p2", {
      signal: ac3.signal,
    });
    const p4 = apiFetch<{ ok: boolean }>("/ontology/entities?project_id=p2", {
      signal: ac4.signal,
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    ac3.abort();
    expect(upstreamSignal?.aborted).toBe(false);
    ac4.abort();
    expect(upstreamSignal?.aborted).toBe(true);
    await expect(p3).rejects.toMatchObject({ name: "AbortError" });
    await expect(p4).rejects.toMatchObject({ name: "AbortError" });
  });
});

describe("session refresh", () => {
  it("shares one refresh request between concurrent callers", async () => {
    let answer!: (response: Response) => void;
    const fetchMock = vi.fn(() => new Promise<Response>((resolve) => { answer = resolve; }));
    vi.stubGlobal("fetch", fetchMock);
    const first = refreshSession();
    const second = refreshSession();
    answer(Response.json({}));
    await expect(Promise.all([first, second])).resolves.toEqual(["refreshed", "refreshed"]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it.each([
    [401, "refused"],
    [403, "refused"],
    [503, "failed"],
  ])("reads a %s from the refresh endpoint as %s", async (status, outcome) => {
    const dispatchEvent = vi.fn();
    vi.stubGlobal("window", { dispatchEvent });
    vi.stubGlobal("fetch", vi.fn(async () => new Response("", { status })));
    await expect(refreshSession()).resolves.toBe(outcome);
    expect(dispatchEvent).toHaveBeenCalledTimes(outcome === "refused" ? 1 : 0);
  });

  it("reads a network error as failed", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("offline"); }));
    await expect(refreshSession()).resolves.toBe("failed");
  });
});
