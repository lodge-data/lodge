import { afterEach, describe, expect, it, vi } from "vitest";
import {
  apiFetch,
  apiFetchArrayBuffer,
  apiFetchCachedArrayBufferResult,
  apiFetchStream,
} from "@/api/client";
import {
  READ_REQUEST_HEADER,
  apiEnvironmentHeaders,
  setApiEnvironmentContext,
} from "@/api/environmentContext";
import { dispatchAppApiRpc } from "./appApiProxyBridge";
import { dispatchAppApiBinaryRpc } from "./appApiBinaryBridge";
import {
  attachAppNetworkFrameBridge,
  workspaceFrameFetch,
} from "./appNetworkFrameBridge";
import type { AppNetworkFrameResponse } from "./appNetworkEmbedProtocol";
import {
  SOURCE_NOT_READ,
  SOURCE_READ_ONLY,
  clearPreviewSourceProjects,
  namedProjects,
} from "./appPreviewSources";
import { dispatchRpc } from "./appRpcDispatch";

vi.mock("@/api/client", () => ({
  apiFetch: vi.fn(),
  apiFetchArrayBuffer: vi.fn(),
  apiFetchCachedArrayBufferResult: vi.fn(),
  apiFetchStream: vi.fn(),
  getApiEnvironmentContext: vi.fn(() => null),
}));
// getViewer also names the previewing Lodge user; these tests are about sources.
vi.mock("@/providers/AuthProvider", () => ({
  readSessionUser: vi.fn(async () => null),
}));

const OWN = "aaaaaaaa-1111-4111-8111-111111111111";
const WORKSPACE = "bbbbbbbb-2222-4222-8222-222222222222";
const SOURCE = "cccccccc-3333-4333-8333-333333333333";
const UNDECLARED = "dddddddd-4444-4444-8444-444444444444";
const PUBLICATION = `/app-workspaces/${WORKSPACE}/publication`;

const fetchMock = vi.mocked(apiFetch);
const signal = new AbortController().signal;

/** The publication answers the sources this person reads through the app. */
function publicationReads(sources: string[]) {
  fetchMock.mockImplementation(async (path: string) => {
    if (path === PUBLICATION) {
      return { publication: { viewer_source_project_ids: sources } };
    }
    if (path.endsWith("/access/me/linked-records")) return { linked_records: [] };
    return { items: [] };
  });
}

const readCalls = () =>
  fetchMock.mock.calls.filter(([path]) => path !== PUBLICATION);

/** The branch a request reads under, as the API client decides it for the
 *  preview's own project on branch `branch-1`. */
function branchOf(url: string, init?: RequestInit): string | null {
  setApiEnvironmentContext({ projectId: OWN, environmentId: "branch-1" });
  try {
    return apiEnvironmentHeaders(init?.headers, url, init?.method).get(
      "X-Lodge-Branch-Id",
    );
  } finally {
    setApiEnvironmentContext(null);
  }
}

afterEach(() => {
  vi.mocked(apiFetch).mockReset();
  vi.mocked(apiFetchArrayBuffer).mockReset();
  vi.mocked(apiFetchCachedArrayBufferResult).mockReset();
  vi.mocked(apiFetchStream).mockReset();
  clearPreviewSourceProjects();
});

describe("named projects", () => {
  it("reads the path segment, every query value and a body's project, never `current`", () => {
    expect(namedProjects(`/projects/${SOURCE}/ontology/effective`, {})).toEqual([SOURCE]);
    expect(
      namedProjects("/ontology/entities/page", { project_id: [OWN, SOURCE.toUpperCase()] }),
    ).toEqual([OWN, SOURCE]);
    expect(namedProjects("/ontology/entities", {}, { project_id: SOURCE })).toEqual([SOURCE]);
    expect(namedProjects("/projects/current/ontology/effective", { project_id: "x" })).toEqual(
      [],
    );
  });
});

describe("preview SDK reads of a source project", () => {
  it("reads a source the published app reads, on its Main", async () => {
    publicationReads([SOURCE]);
    await dispatchAppApiRpc(
      OWN,
      { method: "GET", path: "/ontology/entities/page", query: { project_id: SOURCE } },
      signal,
      WORKSPACE,
    );
    const [[url, init]] = readCalls();
    expect(url).toBe(`/ontology/entities/page?project_id=${SOURCE}`);
    expect(init).toEqual({ headers: { [READ_REQUEST_HEADER]: "1" }, signal });
    expect(branchOf(url as string, init as RequestInit)).toBeNull();
  });

  it("reads a source with a POST page read, on its Main", async () => {
    publicationReads([SOURCE]);
    await dispatchAppApiRpc(
      OWN,
      {
        method: "POST",
        path: "/ontology/entities/page",
        query: { project_id: SOURCE },
        body: {},
      },
      signal,
      WORKSPACE,
    );
    const [[url, init]] = readCalls();
    expect(url).toBe(`/ontology/entities/page?project_id=${SOURCE}`);
    expect(branchOf(url as string, init as RequestInit)).toBeNull();
  });

  it("reads a path-routed source and keeps own-project reads unchanged", async () => {
    publicationReads([SOURCE]);
    await dispatchAppApiRpc(
      OWN,
      { method: "GET", path: `/projects/${SOURCE}/ontology/effective` },
      signal,
      WORKSPACE,
    );
    await dispatchAppApiRpc(
      OWN,
      { method: "GET", path: "/projects/current/ontology/effective" },
      signal,
      WORKSPACE,
    );
    const calls = readCalls();
    expect(calls[0][0]).toBe(`/projects/${SOURCE}/ontology/effective?project_id=${SOURCE}`);
    expect(branchOf(calls[0][0] as string, calls[0][1] as RequestInit)).toBeNull();
    expect(branchOf(calls[1][0] as string, calls[1][1] as RequestInit)).toBe(
      "branch-1",
    );
    expect(calls[1]).toEqual([`/projects/${OWN}/ontology/effective?project_id=${OWN}`, { signal }]);
  });

  it("refuses a project the app does not read, before any read", async () => {
    publicationReads([SOURCE]);
    await expect(
      dispatchAppApiRpc(
        OWN,
        { method: "GET", path: "/ontology/entities/page", query: { project_id: UNDECLARED } },
        signal,
        WORKSPACE,
      ),
    ).rejects.toThrow(SOURCE_NOT_READ);
    expect(readCalls()).toEqual([]);
  });

  it("confines the other project named by an identity read", async () => {
    publicationReads([SOURCE]);
    const read = (peer: unknown) => dispatchAppApiRpc(OWN, {
      method: "GET", path: `/ontology/entities/${OWN}`, query: {resolved_project_id: peer},
    }, signal, WORKSPACE);
    await expect(read(UNDECLARED)).rejects.toThrow(SOURCE_NOT_READ);
    await expect(read([SOURCE, UNDECLARED])).rejects.toThrow(SOURCE_NOT_READ);
    expect(readCalls()).toEqual([]);
    await read(SOURCE);
    expect(readCalls()).toHaveLength(1);
  });

  it("refuses every other project when the app is not published", async () => {
    fetchMock.mockImplementation(async (path: string) =>
      path === PUBLICATION ? { publication: null } : { items: [] },
    );
    await expect(
      dispatchAppApiRpc(
        OWN,
        { method: "GET", path: "/ontology/entities/page", query: { project_id: SOURCE } },
        signal,
        WORKSPACE,
      ),
    ).rejects.toThrow(SOURCE_NOT_READ);
    // Without a workspace there is no publication to ask.
    await expect(
      dispatchAppApiRpc(
        OWN,
        { method: "GET", path: "/ontology/entities/page", query: { project_id: SOURCE } },
        signal,
      ),
    ).rejects.toThrow(SOURCE_NOT_READ);
    expect(readCalls()).toEqual([]);
  });

  it("refuses a write to a source, by query, path or body", async () => {
    publicationReads([SOURCE]);
    for (const request of [
      { method: "POST", path: "/ontology/operation-runs", query: { project_id: SOURCE }, body: {} },
      { method: "POST", path: "/ontology/entities", body: { project_id: SOURCE } },
    ]) {
      await expect(dispatchAppApiRpc(OWN, request, signal, WORKSPACE)).rejects.toThrow(
        SOURCE_READ_ONLY,
      );
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("refuses a request naming two other projects", async () => {
    publicationReads([SOURCE, UNDECLARED]);
    await expect(
      dispatchAppApiRpc(
        OWN,
        {
          method: "GET",
          path: `/projects/${SOURCE}/ontology/effective`,
          query: { project_id: UNDECLARED },
        },
        signal,
        WORKSPACE,
      ),
    ).rejects.toThrow(SOURCE_NOT_READ);
  });

  it("reads a source's packed graph on its Main", async () => {
    publicationReads([SOURCE]);
    vi.mocked(apiFetchCachedArrayBufferResult).mockResolvedValue({
      status: 200,
      buffer: new ArrayBuffer(0),
      headers: new Headers(),
    } as never);
    await dispatchAppApiBinaryRpc(
      OWN,
      { path: "/network/graph/binary", query: { project_id: SOURCE } },
      signal,
      WORKSPACE,
    );
    expect(vi.mocked(apiFetchCachedArrayBufferResult)).toHaveBeenCalledWith(
      `/network/graph/binary?project_id=${SOURCE}`,
      { headers: { [READ_REQUEST_HEADER]: "1" }, signal },
    );
    expect(
      branchOf(`/network/graph/binary?project_id=${SOURCE}`, { method: "GET" }),
    ).toBeNull();
    await expect(
      dispatchAppApiBinaryRpc(
        OWN,
        { path: "/network/graph/binary", query: { project_id: UNDECLARED } },
        signal,
        WORKSPACE,
      ),
    ).rejects.toThrow(SOURCE_NOT_READ);
  });

  it("asks the publication once for a burst of reads, and again after a failure", async () => {
    publicationReads([SOURCE]);
    const read = () =>
      dispatchAppApiRpc(
        OWN,
        { method: "GET", path: "/ontology/entities/page", query: { project_id: SOURCE } },
        signal,
        WORKSPACE,
      );
    await Promise.all([read(), read()]);
    expect(fetchMock.mock.calls.filter(([path]) => path === PUBLICATION)).toHaveLength(1);

    clearPreviewSourceProjects();
    fetchMock.mockRejectedValueOnce(new Error("Service unavailable"));
    await expect(read()).rejects.toThrow("Service unavailable");
    publicationReads([SOURCE]);
    await expect(read()).resolves.toEqual({ items: [] });
  });

  it("reports the sources in getViewer, so sources() matches the published app", async () => {
    publicationReads([SOURCE]);
    await expect(
      dispatchRpc(OWN, { type: "rpc", id: 1, method: "viewer", args: {} }, signal, undefined,
        undefined, undefined, WORKSPACE),
    ).resolves.toMatchObject({ preview: true, sourceProjectIds: [SOURCE] });
  });
});

function frameResult(
  port: MessagePort,
  path: string,
  init: { method: string; headers: [string, string][]; body: string | null },
): Promise<AppNetworkFrameResponse> {
  const result = new Promise<AppNetworkFrameResponse>((resolve) => {
    port.addEventListener("message", (event) => resolve(event.data), { once: true });
    port.start();
  });
  port.postMessage({ type: "fetch", requestId: 1, path, init });
  return result;
}

describe("embedded network frame reads of a source project", () => {
  const frame = () => {
    const channel = new MessageChannel();
    const connection = attachAppNetworkFrameBridge(
      channel.port1,
      workspaceFrameFetch(OWN, WORKSPACE),
    );
    return { port: channel.port2, dispose: () => connection.dispose() };
  };
  const get = { method: "GET", headers: [] as [string, string][], body: null };

  it("reads a source the app reads with GET, on its Main", async () => {
    publicationReads([SOURCE]);
    vi.mocked(apiFetchStream).mockResolvedValue(new Response("{}"));
    const { port, dispose } = frame();
    await expect(
      frameResult(port, `/network/graph?project_id=${SOURCE}`, get),
    ).resolves.toMatchObject({ type: "fetch-result", status: 200 });
    const [path, init] = vi.mocked(apiFetchStream).mock.calls[0];
    expect(path).toBe(`/network/graph?project_id=${SOURCE}`);
    const headers = init?.headers as Headers;
    expect(headers.has(READ_REQUEST_HEADER)).toBe(false);
    expect(headers.get("X-Lodge-Project-Id")).toBe(OWN);
    expect(branchOf(path, init)).toBeNull();
    dispose();
  });

  it("does not let the frame choose Main for its own project", async () => {
    publicationReads([SOURCE]);
    vi.mocked(apiFetchStream).mockResolvedValue(new Response("{}"));
    const { port, dispose } = frame();
    await frameResult(port, `/network/graph?project_id=${OWN}`, {
      ...get,
      headers: [[READ_REQUEST_HEADER, "1"]],
    });
    const [path, init] = vi.mocked(apiFetchStream).mock.calls[0];
    const headers = init?.headers as Headers;
    expect(headers.has(READ_REQUEST_HEADER)).toBe(false);
    expect(branchOf(path, init)).toBe("branch-1");
    expect(fetchMock).not.toHaveBeenCalled();
    dispose();
  });

  it.each([
    [`/network/graph?project_id=${UNDECLARED}`, get,
      "The embedded network requested an unsupported API path."],
    [`/realtime/projects/${UNDECLARED}/operational-map/events`, get,
      "The embedded network requested an unsupported API path."],
    [`/network//projects/${UNDECLARED}/graph`, get,
      "The embedded network requested an unsupported API path."],
    [`/network/basemap/${UNDECLARED}/streets/config`, get,
      "The embedded network requested an unsupported API path."],
    [`/network/graph?project_id=${OWN}&project_id=${SOURCE}`, get,
      "The embedded network requested an unsupported API path."],
    ["/network/geo/object-states", {
      method: "POST",
      headers: [["content-type", "application/json"]] as [string, string][],
      body: JSON.stringify({ project_id: UNDECLARED }),
    }, "The embedded network request crossed project scope."],
    ["/network/geo/object-states", {
      method: "POST",
      headers: [["content-type", "application/json"]] as [string, string][],
      body: JSON.stringify({ project_id: SOURCE }),
    }, "The embedded network reads a source project with GET requests only."],
  ])("refuses %s naming a project it may not use that way", async (path, init, error) => {
    publicationReads([SOURCE]);
    const { port, dispose } = frame();
    await expect(frameResult(port, path, init)).resolves.toMatchObject({
      type: "request-result",
      error,
    });
    expect(apiFetchStream).not.toHaveBeenCalled();
    dispose();
  });
});
