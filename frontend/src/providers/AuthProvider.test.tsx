// @vitest-environment jsdom
import { StrictMode, act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AuthProvider, useAuth } from "./AuthProvider";
import { RequireAuth } from "@/components/layout/RequireAuth";

const mocks = vi.hoisted(() => ({ boundary: vi.fn(), clear: vi.fn() }));
vi.mock("@/lib/authBoundary", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/authBoundary")>(),
  publishAuthBoundary: mocks.boundary,
}));
vi.mock("@/lib/offline/clearOfflineCache", () => ({ clearOfflineCache: mocks.clear }));
vi.mock("@/components/layout/FullScreenLoader", () => ({ FullScreenLoader: () => <p>Loading session</p> }));

let root: Root;
let host: HTMLDivElement;
let refresh: () => Promise<void>;
let clock = 0;
const person = { user_id: "user-a", email: "user@example.test", force_password_change: false };
const fetchMock = vi.fn<typeof fetch>();

function Session() {
  const auth = useAuth();
  refresh = auth.refresh;
  return <RequireAuth><button>Protected action</button></RequireAuth>;
}

async function mount(strict = false) {
  const app = <AuthProvider><MemoryRouter initialEntries={["/work"]}><Routes>
    <Route path="/work" element={<Session />} />
    <Route path="/login" element={<p>Login page</p>} />
  </Routes></MemoryRouter></AuthProvider>;
  await act(async () => root.render(strict ? <StrictMode>{app}</StrictMode> : app));
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(1_800_000_000_000 + (++clock * 5000)));
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockReset();
  mocks.boundary.mockClear();
  mocks.clear.mockClear();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it.each(["unavailable", "network", "empty message", "malformed", "missing identity"])("recovers from %s without logging out or showing protected actions", async (failure) => {
  if (failure === "unavailable") fetchMock.mockResolvedValueOnce(new Response("Unavailable", { status: 503 }));
  else if (failure === "network") fetchMock.mockRejectedValueOnce(new TypeError("Network unavailable"));
  else if (failure === "empty message") fetchMock.mockRejectedValueOnce(new Error(""));
  else fetchMock.mockResolvedValueOnce(Response.json(failure === "malformed" ? null : {}));
  fetchMock.mockResolvedValueOnce(Response.json(person));
  await mount();
  expect(host.textContent).toContain("Could not verify your session");
  expect(host.textContent).not.toContain("Login page");
  expect(host.textContent).not.toContain("Protected action");
  expect(mocks.boundary).not.toHaveBeenCalledWith(false);
  await act(async () => host.querySelector("button")!.click());
  expect(host.textContent).toContain("Protected action");
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

it("retains the known identity but blocks the app after failed revalidation", async () => {
  fetchMock.mockResolvedValueOnce(Response.json(person));
  await mount();
  expect(host.textContent).toContain("Protected action");
  fetchMock.mockResolvedValueOnce(new Response("Unavailable", { status: 503 }));
  await act(async () => refresh());
  expect(host.textContent).toContain("Could not verify your session");
  expect(host.textContent).not.toContain("Protected action");
  expect(mocks.boundary).not.toHaveBeenCalledWith(false);
  expect(mocks.clear).not.toHaveBeenCalled();
  fetchMock.mockResolvedValueOnce(Response.json(person));
  await act(async () => host.querySelector("button")!.click());
  expect(host.textContent).toContain("Protected action");
});

it("routes a definitive 403 to ordinary sign-in without refreshing", async () => {
  fetchMock.mockResolvedValueOnce(new Response("Refused", { status: 403 }));
  await mount();
  expect(host.textContent).toContain("Login page");
  expect(host.textContent).not.toContain("Could not verify your session");
  expect(mocks.boundary).toHaveBeenCalledWith(false);
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it.each([401, 403])("routes a 401 to sign-in when the refresh is refused with %s", async (status) => {
  fetchMock.mockResolvedValueOnce(new Response("Expired", { status: 401 }));
  fetchMock.mockResolvedValueOnce(new Response("Refused", { status }));
  await mount();
  expect(host.textContent).toContain("Login page");
  expect(host.textContent).not.toContain("Could not verify your session");
  expect(mocks.boundary).toHaveBeenCalledWith(false);
  expect(fetchMock.mock.calls[1][0]).toBe("/api/auth/refresh");
});

it("keeps a session whose access cookie expired but whose refresh cookie is valid", async () => {
  fetchMock.mockResolvedValueOnce(new Response("Expired", { status: 401 }));
  fetchMock.mockResolvedValueOnce(Response.json({}));
  fetchMock.mockResolvedValueOnce(Response.json(person));
  await mount();
  expect(host.textContent).toContain("Protected action");
  expect(host.textContent).not.toContain("Login page");
  expect(fetchMock.mock.calls.map((call) => call[0])).toEqual(["/api/auth/me", "/api/auth/refresh", "/api/auth/me"]);
  expect(fetchMock.mock.calls[1][1]).toMatchObject({ method: "POST", credentials: "include" });
});

it("shows a recoverable error when the refresh itself fails", async () => {
  fetchMock.mockResolvedValueOnce(new Response("Expired", { status: 401 }));
  fetchMock.mockResolvedValueOnce(new Response("Unavailable", { status: 503 }));
  await mount();
  expect(host.textContent).toContain("Could not verify your session");
  expect(host.textContent).not.toContain("Login page");
  expect(mocks.boundary).not.toHaveBeenCalledWith(false);
});

it("keeps StrictMode session checks coalesced", async () => {
  let resolve!: (value: Response) => void;
  fetchMock.mockImplementationOnce(() => new Promise((done) => { resolve = done; }));
  await mount(true);
  expect(fetchMock).toHaveBeenCalledTimes(1);
  await act(async () => resolve(Response.json(person)));
  expect(host.textContent).toContain("Protected action");
});

it("clears the recoverable error when a definitive session-expired event arrives", async () => {
  fetchMock.mockResolvedValueOnce(new Response("Unavailable", { status: 503 }));
  await mount();
  await act(async () => window.dispatchEvent(new Event("lodge:session-expired")));
  expect(host.textContent).toContain("Login page");
  expect(host.textContent).not.toContain("Could not verify your session");
});

it("does not restore an expired identity from an older in-flight check or its cache", async () => {
  fetchMock.mockResolvedValueOnce(Response.json(person));
  await mount();
  let resolve!: (value: Response) => void;
  fetchMock.mockImplementationOnce(() => new Promise((done) => { resolve = done; }));
  await act(async () => { void refresh(); });
  await act(async () => window.dispatchEvent(new Event("lodge:session-expired")));
  await act(async () => resolve(Response.json(person)));
  expect(host.textContent).toContain("Login page");
  expect(mocks.boundary.mock.lastCall).toEqual([false]);
  await act(async () => root.render(null));
  await mount();
  expect(host.textContent).toContain("Login page");
  expect(fetchMock).toHaveBeenCalledTimes(2);
});
