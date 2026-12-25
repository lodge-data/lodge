// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { setApiEnvironmentContext } from "@/api/environmentContext";
import { ApiRequestError } from "@/api/response";
import { publishAuthBoundary } from "@/lib/authBoundary";
import { useAssetFetch, type AssetFetchState } from "./useAssetFetch";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", async (actual) => ({
  ...(await actual<typeof import("@/api/client")>()),
  apiFetch,
}));

let host: HTMLDivElement;
let root: Root;
let seen: AssetFetchState<{ id: string }>[] = [];
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  seen = [];
  apiFetch.mockReset();
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  setApiEnvironmentContext(null);
});

function Probe({ path }: { path: string }) {
  seen.push(useAssetFetch<{ id: string }>(path));
  return null;
}

async function load(path: string) {
  await act(async () => root.render(<Probe key={Math.random()} path={path} />));
  await act(async () => {});
  return seen.at(-1);
}

it("does not paint one branch's cached record on another branch", async () => {
  setApiEnvironmentContext({ projectId: "p", environmentId: "branch" });
  apiFetch.mockResolvedValueOnce({ id: "branch-only" });
  expect(await load("/ontology/entities/x")).toMatchObject({
    status: "ready",
    data: { id: "branch-only" },
  });

  setApiEnvironmentContext({ projectId: "p", environmentId: null });
  apiFetch.mockRejectedValueOnce(
    new ApiRequestError({
      status: 404,
      message: "Entity is not on this branch",
      rawDetail: {
        code: "entity_not_on_branch",
        message: "Entity is not on this branch",
      },
    }),
  );
  seen = [];
  const state = await load("/ontology/entities/x");
  expect(seen.some((s) => s.status === "ready")).toBe(false);
  expect(state).toMatchObject({
    status: "error",
    code: "entity_not_on_branch",
  });
});

it("leaves the code empty for a plain error", async () => {
  apiFetch.mockRejectedValueOnce(
    new ApiRequestError({
      status: 404,
      message: "Entity not found",
      rawDetail: "Entity not found",
    }),
  );
  const state = await load("/ontology/entities/missing");
  expect(state).toMatchObject({ status: "error", message: "Entity not found" });
  expect(state && "code" in state ? state.code : undefined).toBeUndefined();
});

it("does not reuse an old session's late response after a new sign-in", async () => {
  publishAuthBoundary(true);
  let resolveOld!: (value: { id: string }) => void;
  apiFetch.mockReturnValueOnce(new Promise((resolve) => { resolveOld = resolve; }));
  await act(async () => root.render(<Probe path="/ontology/entities/session-race" />));
  await act(async () => root.unmount());
  publishAuthBoundary(false);
  publishAuthBoundary(true);
  await act(async () => resolveOld({ id: "old-private-record" }));

  root = createRoot(host);
  apiFetch.mockReturnValueOnce(new Promise(() => {}));
  seen = [];
  await act(async () => root.render(<Probe path="/ontology/entities/session-race" />));
  expect(seen.some((state) => state.status === "ready")).toBe(false);
});

it("does not expose the previous record while a new path loads", async () => {
  apiFetch.mockResolvedValueOnce({ id: "first" });
  await act(async () => root.render(<Probe path="/ontology/entities/first" />));
  expect(seen.at(-1)).toMatchObject({ status: "ready", data: { id: "first" } });
  apiFetch.mockReturnValueOnce(new Promise(() => {}));
  seen = [];
  await act(async () => root.render(<Probe path="/ontology/entities/second" />));
  expect(seen.every((state) => state.status !== "ready")).toBe(true);
});

it("refetches when the same mounted page changes branch", async () => {
  setApiEnvironmentContext({ projectId: "p", environmentId: "branch" });
  apiFetch.mockResolvedValueOnce({ id: "branch-record" });
  await act(async () => root.render(<Probe path="/ontology/entities/context-change" />));
  setApiEnvironmentContext({ projectId: "p", environmentId: null });
  apiFetch.mockResolvedValueOnce({ id: "main-record" });
  seen = [];
  await act(async () => root.render(<Probe path="/ontology/entities/context-change" />));
  expect(seen[0]).toMatchObject({ status: "loading" });
  expect(seen.at(-1)).toMatchObject({ status: "ready", data: { id: "main-record" } });
});

it.each([403, 404])("discards cached content when revalidation returns %s", async (status) => {
  const path = `/ontology/entities/inaccessible-${status}`;
  apiFetch.mockResolvedValueOnce({ id: "previously-readable" });
  await load(path);
  apiFetch.mockRejectedValueOnce(new ApiRequestError({ status, message: "Not available" }));
  expect(await load(path)).toMatchObject({ status: "error" });
  apiFetch.mockReturnValueOnce(new Promise(() => {}));
  seen = [];
  await load(path);
  expect(seen.every((state) => state.status !== "ready")).toBe(true);
});

it.each([403, 404])("ignores another mounted request's late success after %s", async (status) => {
  const path = `/ontology/entities/concurrent-denial-${status}`;
  let rejectDenied!: (error: unknown) => void;
  let resolveOld!: (value: { id: string }) => void;
  apiFetch.mockReturnValueOnce(new Promise((_resolve, reject) => { rejectDenied = reject; }));
  apiFetch.mockReturnValueOnce(new Promise((resolve) => { resolveOld = resolve; }));
  await act(async () => root.render(<><Probe path={path} /><Probe path={path} /></>));
  await act(async () => rejectDenied(new ApiRequestError({ status, message: "Not available" })));
  expect(seen.slice(-2).map((state) => state.status)).toEqual(["error", "error"]);
  seen = [];
  await act(async () => resolveOld({ id: "revoked-record" }));
  expect(seen.every((state) => state.status !== "ready")).toBe(true);
  apiFetch.mockReturnValueOnce(new Promise(() => {}));
  seen = [];
  await load(path);
  expect(seen.every((state) => state.status !== "ready")).toBe(true);
});
