import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { entityRead, peekEntityRead, forgetEntityReads, prepareEntityReads } from "./entityReadCache";
import { publishAuthBoundary } from "@/lib/authBoundary";
import { setApiEnvironmentContext } from "@/api/environmentContext";
import { setApiFetchTransport, requestApi } from "@/api/transport";
const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => api);
beforeEach(() => { forgetEntityReads(); api.apiFetch.mockReset(); api.apiFetch.mockResolvedValue({name: "Current"}); });
afterEach(() => vi.useRealTimers());
describe("card read sharing", () => {
  it("renders a prepared complete answer synchronously and expires it", async () => {
    const read = entityRead("/brief", 1);
    expect(entityRead("/brief", 2)).toBe(read);
    await read;
    expect(peekEntityRead("/brief", 2)).toEqual({name: "Current"});
    expect(peekEntityRead("/brief", 2010)).toBeUndefined();
  });
  it("does not reuse another branch or credential scope, even after an old read resolves", async () => {
    publishAuthBoundary(true);
    let resolve!: (value: unknown) => void;
    api.apiFetch.mockReturnValueOnce(new Promise((done) => {resolve = done;}));
    const old = entityRead("/brief");
    setApiEnvironmentContext({projectId:"p", environmentId:"branch"});
    resolve({name:"Previous branch"}); await old;
    await prepareEntityReads([old]);
    expect(peekEntityRead("/brief")).toBeUndefined();
    await entityRead("/brief");
    publishAuthBoundary(false);
    expect(peekEntityRead("/brief")).toBeUndefined();
    expect(api.apiFetch).toHaveBeenCalledTimes(2);
  });
  it("invalidates on transport replacement and both sides of a write", async () => {
    await entityRead("/brief");
    let finish!: (response: Response) => void;
    setApiFetchTransport(() => new Promise((resolve) => {finish = resolve;}));
    expect(peekEntityRead("/brief")).toBeUndefined();
    await entityRead("/brief");
    const write = requestApi("/api", "/record", {method:"PATCH"});
    expect(peekEntityRead("/brief")).toBeUndefined();
    await entityRead("/brief");
    finish(Response.json({})); await write;
    expect(peekEntityRead("/brief")).toBeUndefined();
    setApiFetchTransport(null);
  });
  it("retries failures and bounds speculative reads", async () => {
    api.apiFetch.mockRejectedValueOnce(new Error("Unavailable"));
    await expect(entityRead("/brief")).rejects.toThrow("Unavailable");
    await entityRead("/brief");
    for(let i=0;i<17;i++) await entityRead(`/brief/${i}`);
    expect(peekEntityRead("/brief")).toBeUndefined();
  });
});

it("keeps prepared cards across map query POSTs while invalidating an actual map write", async () => {
  setApiFetchTransport(async () => Response.json({}));
  await entityRead("/brief");
  for (const path of ["structures", "object-states", "tracks", "object-states?actions_only=true"]) {
    await requestApi("/api", `/network/geo/${path}${path.includes("?") ? "&" : "?"}project_id=p`, {method:"POST"});
    expect(peekEntityRead("/brief")).toEqual({name:"Current"});
  }
  await requestApi("/api", "/network/geo/space-time-search/run/cancel", {method:"POST"});
  expect(peekEntityRead("/brief")).toBeUndefined();
  setApiFetchTransport(null);
});

it.each([401, 403])("clears a prepared answer when a read is refused with %s", async (status) => {
  setApiFetchTransport(async () => new Response(null, {status}));
  await entityRead("/brief");
  await requestApi("/api", "/private-record", {method:"GET"});
  expect(peekEntityRead("/brief")).toBeUndefined();
  setApiFetchTransport(null);
});

it("keeps a slow in-flight read shared until it completes", async () => {
  vi.useFakeTimers();vi.setSystemTime(0);
  let finish!: (value: unknown) => void;
  api.apiFetch.mockReturnValueOnce(new Promise(resolve => {finish=resolve;}));
  const first = entityRead("/pending");
  await vi.advanceTimersByTimeAsync(3000);
  expect(entityRead("/pending")).toBe(first);
  expect(api.apiFetch).toHaveBeenCalledTimes(1);
  finish({name:"Complete"});await first;
  expect(peekEntityRead("/pending")).toEqual({name:"Complete"});
});
it("expires prepared sections together without extending an all-hit preparation", async () => {
  vi.useFakeTimers();vi.setSystemTime(0);
  await entityRead("/unrelated");
  const summary = entityRead("/summary");await summary;
  let finish!: (value: unknown) => void;
  api.apiFetch.mockReturnValueOnce(new Promise(resolve => {finish=resolve;}));
  const brief = entityRead("/brief");
  const prepared = prepareEntityReads([summary,brief]);
  await vi.advanceTimersByTimeAsync(2500);
  await entityRead("/later");
  await vi.advanceTimersByTimeAsync(500);
  finish({name:"Brief"});await prepared;
  expect(peekEntityRead("/summary")).toEqual({name:"Current"});
  expect(peekEntityRead("/brief")).toEqual({name:"Brief"});
  expect(peekEntityRead("/unrelated")).toBeUndefined();
  await vi.advanceTimersByTimeAsync(1501);
  expect(peekEntityRead("/later")).toBeUndefined();
  await prepareEntityReads([entityRead("/summary"),entityRead("/brief")]);
  await vi.advanceTimersByTimeAsync(500);
  expect(peekEntityRead("/summary")).toBeUndefined();
  expect(peekEntityRead("/brief")).toBeUndefined();
  expect(api.apiFetch).toHaveBeenCalledTimes(4);
});

it("does not transfer another configuration's expiry to an older brief", async () => {
  vi.useFakeTimers();vi.setSystemTime(0);
  const summary = entityRead("/summary");await summary;
  let finish!: (value: unknown) => void;
  api.apiFetch.mockReturnValueOnce(new Promise(resolve => {finish=resolve;}));
  const first = entityRead("/brief/first");
  const prepared = prepareEntityReads([summary,first]);
  await vi.advanceTimersByTimeAsync(3000);
  finish({name:"First brief"});await prepared;
  await vi.advanceTimersByTimeAsync(1500);
  const second = entityRead("/brief/second");await second;
  await prepareEntityReads([summary,second]);
  await vi.advanceTimersByTimeAsync(400);
  await prepareEntityReads([summary,first]);
  await vi.advanceTimersByTimeAsync(101);
  expect(peekEntityRead("/brief/first")).toBeUndefined();
  expect(peekEntityRead("/brief/second")).toEqual({name:"Current"});
});

it.each([0,15])("protects a preparation with %i previously cached reads while keeping the cache bounded", async (count) => {
  vi.useFakeTimers();vi.setSystemTime(0);
  await entityRead("/summary");
  for(let i=0;i<count;i++) await entityRead(`/warm/${i}`);
  const summary = entityRead("/summary");await summary;
  let finish!: (value: unknown) => void;
  api.apiFetch.mockReturnValueOnce(new Promise(resolve => {finish=resolve;}));
  const brief = entityRead("/brief");
  const prepared = prepareEntityReads([summary,brief]);
  await vi.advanceTimersByTimeAsync(2500);
  for(let i=0;i<17;i++) await entityRead(`/other/${i}`);
  expect(peekEntityRead("/summary")).toEqual({name:"Current"});
  expect(peekEntityRead("/other/0")).toBeUndefined();
  expect(peekEntityRead("/other/16")).toEqual({name:"Current"});
  finish({name:"Brief"});await prepared;
  expect(peekEntityRead("/summary")).toEqual({name:"Current"});
  expect(peekEntityRead("/brief")).toEqual({name:"Brief"});
});
it("releases preparation retention when a section fails", async () => {
  vi.useFakeTimers();vi.setSystemTime(0);
  const summary = entityRead("/summary");await summary;
  let fail!: (reason: Error) => void;
  api.apiFetch.mockReturnValueOnce(new Promise((_,reject) => {fail=reject;}));
  const brief = entityRead("/brief");
  const prepared = prepareEntityReads([summary,brief]);
  const failure = expect(prepared).rejects.toThrow("Unavailable");
  await vi.advanceTimersByTimeAsync(3000);
  expect(peekEntityRead("/summary")).toEqual({name:"Current"});
  fail(new Error("Unavailable"));await failure;
  expect(peekEntityRead("/summary")).toBeUndefined();
  expect(peekEntityRead("/brief")).toBeUndefined();
});

it("clears a preparation across sign-out even when its old brief resolves later", async () => {
  vi.useFakeTimers();vi.setSystemTime(0);publishAuthBoundary(true);
  api.apiFetch.mockResolvedValueOnce({name:"Private fields"});
  const summary = entityRead("/summary");await summary;
  let finish!: (value: unknown) => void;
  api.apiFetch.mockReturnValueOnce(new Promise(resolve => {finish=resolve;}));
  const brief = entityRead("/brief");
  const prepared = prepareEntityReads([summary,brief]);
  publishAuthBoundary(false);
  expect(peekEntityRead("/summary")).toBeUndefined();
  finish({name:"Private brief"});await prepared;
  expect(peekEntityRead("/summary")).toBeUndefined();
  expect(peekEntityRead("/brief")).toBeUndefined();
});
