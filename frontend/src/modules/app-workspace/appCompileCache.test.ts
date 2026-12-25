// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { AUTH_BOUNDARY_EVENT } from "@/lib/authBoundary";
import {
  appCompileKey,
  compileAppSourceCached,
  forgetAppCompileMemoryForTests,
} from "./appCompileCache";
import type { AppCompileResult } from "./types";

const compiler = vi.hoisted(() => ({
  compile: null as unknown as (...args: unknown[]) => Promise<AppCompileResult>,
}));
vi.mock("./appCompiler", () => ({
  compileAppSource: (...args: unknown[]) => compiler.compile(...args),
}));

/** Cache Storage, in memory: enough of the API for the store. */
class FakeCache {
  entries = new Map<string, string>();
  async match(url: string) {
    const body = this.entries.get(url);
    return body === undefined ? undefined : new Response(body);
  }
  async put(url: string, response: Response) {
    this.entries.delete(url);
    this.entries.set(url, await response.text());
  }
  async keys() {
    return [...this.entries.keys()];
  }
  async delete(url: string) {
    return this.entries.delete(url);
  }
}
let store: FakeCache;
const fakeCaches = {
  open: async () => store,
  delete: async () => {
    store = new FakeCache();
    return true;
  },
};

const files = { "src/App.tsx": "export default () => null;" };
const deps = { react: "19.2.5" };
const output = (n: number): AppCompileResult => ({
  javascript: `run(${n})`,
  css: "",
  warnings: [],
});

beforeEach(() => {
  store = new FakeCache();
  vi.stubGlobal("caches", fakeCaches);
});
afterEach(async () => {
  window.dispatchEvent(new CustomEvent(AUTH_BOUNDARY_EVENT));
  await storeSettles();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

async function storeSettles() {
  for (let i = 0; i < 5; i += 1) await new Promise((r) => setTimeout(r, 0));
}

it("compiles unchanged inputs once, sharing a run that is in flight", async () => {
  const compile = vi.fn(async () => output(1));
  compiler.compile = compile;
  const [a, b] = await Promise.all([
    compileAppSourceCached(files, deps),
    compileAppSourceCached({ ...files }, { ...deps }),
  ]);
  const c = await compileAppSourceCached(files, deps);
  expect(compile).toHaveBeenCalledTimes(1);
  expect([a, b, c]).toEqual([output(1), output(1), output(1)]);
});

it("keys on every input and on the compiler digest, not on key order", async () => {
  const base = await appCompileKey(files, deps, "build-a");
  expect(
    await appCompileKey({ "src/b.ts": "1", "src/a.ts": "2" }, {}, "build-a"),
  ).toBe(await appCompileKey({ "src/a.ts": "2", "src/b.ts": "1" }, {}, "build-a"));
  expect(await appCompileKey({ "src/App.tsx": "changed" }, deps, "build-a")).not.toBe(base);
  expect(await appCompileKey(files, { react: "19.2.6" }, "build-a")).not.toBe(base);
  expect(await appCompileKey(files, deps, "build-b")).not.toBe(base);
});

it("never keeps a failed compile", async () => {
  const compile = vi
    .fn<() => Promise<AppCompileResult>>()
    .mockRejectedValueOnce(new Error("syntax"))
    .mockResolvedValueOnce(output(2));
  compiler.compile = compile;
  await expect(compileAppSourceCached(files, deps)).rejects.toThrow("syntax");
  await storeSettles();
  expect(store.entries.size).toBe(0);
  expect(await compileAppSourceCached(files, deps)).toEqual(output(2));
  expect(compile).toHaveBeenCalledTimes(2);
});

it("answers a reload from stored output until it is a day old", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  const compile = vi.fn(async () => output(3));
  compiler.compile = compile;
  await compileAppSourceCached(files, deps);
  await storeSettles();
  expect(store.entries.size).toBe(1);

  // A reload: memory is gone, the store is not.
  forgetAppCompileMemoryForTests();
  expect(await compileAppSourceCached(files, deps)).toEqual(output(3));
  expect(compile).toHaveBeenCalledTimes(1);

  forgetAppCompileMemoryForTests();
  vi.setSystemTime(Date.now() + 24 * 60 * 60 * 1000 + 1);
  await compileAppSourceCached(files, deps);
  expect(compile).toHaveBeenCalledTimes(2);
});

it("forgets every compile when the signed-in account changes", async () => {
  const compile = vi.fn(async () => output(4));
  compiler.compile = compile;
  await compileAppSourceCached(files, deps);
  await storeSettles();
  expect(store.entries.size).toBe(1);

  window.dispatchEvent(new CustomEvent(AUTH_BOUNDARY_EVENT));
  await storeSettles();
  expect(store.entries.size).toBe(0);
  await compileAppSourceCached(files, deps);
  expect(compile).toHaveBeenCalledTimes(2);
});

it("still compiles when the browser offers no store", async () => {
  vi.stubGlobal("caches", undefined);
  const compile = vi.fn(async () => output(5));
  compiler.compile = compile;
  expect(await compileAppSourceCached(files, deps)).toEqual(output(5));
});

it("does not restore a signed-out account's output when a build finishes late", async () => {
  let finish!: (result: AppCompileResult) => void;
  const started = new Promise<void>((resolve) => {
    compiler.compile = () => new Promise<AppCompileResult>((complete) => {
      finish = complete;
      resolve();
    });
  });
  const pending = compileAppSourceCached(files, deps);
  await started;
  window.dispatchEvent(new CustomEvent(AUTH_BOUNDARY_EVENT));
  finish(output(6));
  await pending;
  await storeSettles();
  expect(store.entries.size).toBe(0);
});
