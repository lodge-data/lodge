import { AUTH_BOUNDARY_EVENT } from "@/lib/authBoundary";
import { compileAppSource } from "./appCompiler";
import type { AppCompileResult } from "./types";

/**
 * Compiled app output, reused while the exact build inputs are unchanged.
 *
 * Compiling an app in the browser starts esbuild's WebAssembly, fetches its
 * dependencies, bundles them and builds its Tailwind CSS: seconds on every
 * open of an unchanged app. The key covers everything the output depends on:
 * the app's source and pinned dependencies, and the compiler digest (which
 * fixes the SDK modules, the compiler settings and the Tailwind base). Failed
 * compiles are never kept. Stored output expires after a day, so transitive
 * dependency ranges that esm.sh resolves are re-resolved at least daily.
 */

const STORE_NAME = "lodge-app-compiles-v1";
// Outputs run to megabytes; older ones are a store read away.
const MAX_MEMORY_ENTRIES = 3;
const MAX_STORED_ENTRIES = 12;
const STORED_TTL_MS = 24 * 60 * 60 * 1000;

const memory = new Map<string, Promise<AppCompileResult>>();

let session = 0;
let storePromise: Promise<Cache | null> | null = null;

/** Compiled output holds the app's source: none of it outlives a sign-out
 * or account switch in this browser. This listens to the DOM event, which
 * fires only on a change; `subscribeAuthBoundary` would also replay the
 * current state on load and empty the store on every visit. */
async function forgetAll() {
  session += 1;
  memory.clear();
  storePromise = null;
  if (typeof caches === "undefined") return;
  try {
    await caches.delete(STORE_NAME);
  } catch (error) {
    console.warn("App compile store could not be cleared", error);
  }
}

if (typeof window !== "undefined") {
  window.addEventListener(AUTH_BOUNDARY_EVENT, () => void forgetAll());
}

type Stored = { storedAt: number; result: AppCompileResult };

function sortedEntries(record: Record<string, string>): [string, string][] {
  return Object.entries(record).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
}

export async function appCompileKey(
  sourceFiles: Record<string, string>,
  dependencies: Record<string, string>,
  compilerId: string = __LODGE_APP_COMPILER_ID__,
): Promise<string> {
  const material = JSON.stringify([
    compilerId,
    sortedEntries(sourceFiles),
    sortedEntries(dependencies),
  ]);
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(material),
  );
  return Array.from(new Uint8Array(digest), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
}

function storeUrl(key: string): string {
  // Cache Storage keys are requests; this path is never fetched.
  return `/__lodge_app_compile__/${key}`;
}

function openStore(): Promise<Cache | null> {
  storePromise ??= (async () => {
    if (typeof caches === "undefined") return null;
    try {
      return await caches.open(STORE_NAME);
    } catch (error) {
      console.warn("App compile store unavailable", error);
      return null;
    }
  })();
  return storePromise;
}

async function readStored(key: string): Promise<AppCompileResult | null> {
  const store = await openStore();
  if (!store) return null;
  try {
    const response = await store.match(storeUrl(key));
    if (!response) return null;
    const stored = (await response.json()) as Stored;
    if (Date.now() - stored.storedAt <= STORED_TTL_MS) return stored.result;
    await store.delete(storeUrl(key));
    return null;
  } catch (error) {
    console.warn("App compile store read failed", error);
    return null;
  }
}

async function writeStored(key: string, result: AppCompileResult) {
  const store = await openStore();
  if (!store) return;
  try {
    const body: Stored = { storedAt: Date.now(), result };
    await store.put(
      storeUrl(key),
      new Response(JSON.stringify(body), {
        headers: { "Content-Type": "application/json" },
      }),
    );
    const keys = await store.keys();
    // Cache Storage lists keys in insertion order: the oldest go first.
    const stale = keys.slice(0, Math.max(0, keys.length - MAX_STORED_ENTRIES));
    await Promise.all(stale.map((request) => store.delete(request)));
  } catch (error) {
    console.warn("App compile store write failed", error);
  }
}

function remember(key: string, compile: Promise<AppCompileResult>) {
  memory.delete(key);
  memory.set(key, compile);
  while (memory.size > MAX_MEMORY_ENTRIES) {
    const oldest = memory.keys().next().value as string;
    memory.delete(oldest);
  }
  compile.catch(() => {
    if (memory.get(key) === compile) memory.delete(key);
  });
}

/** `compileAppSource`, answered from earlier output for the same inputs when
 * there is some. Identical compiles that start together share one run.
 * Publishing compiles fresh: it calls `compileAppSource` itself. */
export async function compileAppSourceCached(
  sourceFiles: Record<string, string>,
  dependencies: Record<string, string>,
): Promise<AppCompileResult> {
  const startedIn = session;
  const key = await appCompileKey(sourceFiles, dependencies);
  if (startedIn !== session) throw new Error("App session changed.");
  const known = memory.get(key);
  if (known) {
    remember(key, known);
    return known;
  }
  const run = (async () => {
    const stored = await readStored(key);
    if (stored) return stored;
    const result = await compileAppSource(sourceFiles, dependencies);
    // Storing must not hold back this run's paint.
    if (startedIn === session) void writeStored(key, result);
    return result;
  })();
  remember(key, run);
  return run;
}

/** A page reload, for tests: memory goes, the store stays. */
export function forgetAppCompileMemoryForTests() {
  memory.clear();
  storePromise = null;
}
