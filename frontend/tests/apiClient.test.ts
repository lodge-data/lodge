import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiRequestError, apiFetch } from "../src/api/client";
import { setApiErrorTranslator } from "../src/api/response";
import { setActiveLocale } from "../src/lib/i18n";

/**
 * Hand-rolled fetch mock so we can count invocations precisely.
 * Returns the same JSON body every call; the dedup logic should
 * coalesce concurrent identical GETs into a single network roundtrip.
 */
function mockFetch(body: unknown = { ok: true }) {
  const fn = vi.fn(async () => {
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

beforeEach(() => {
  vi.unstubAllGlobals();
  setActiveLocale("en");
  setApiErrorTranslator(null);
});

afterEach(() => {
  setActiveLocale("en");
  setApiErrorTranslator(null);
  vi.unstubAllGlobals();
});

describe("localized API transport", () => {
  it("sends the active locale in Accept-Language", async () => {
    const fetchSpy = mockFetch();
    setActiveLocale("zh-TW");

    await apiFetch("/localized");

    const init = fetchSpy.mock.calls[0]?.[1] as RequestInit;
    expect(new Headers(init.headers).get("Accept-Language")).toBe("zh-TW");
  });

  it("localizes backend error messages at the response boundary", async () => {
    setApiErrorTranslator((message) =>
      message === "Asset not found" ? "找不到資產" : message,
    );
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(JSON.stringify({ detail: "Asset not found" }), {
            status: 404,
            headers: { "Content-Type": "application/json" },
          }),
      ),
    );

    await expect(apiFetch("/missing-asset")).rejects.toMatchObject({
      message: "找不到資產",
      detail: "找不到資產",
    });
  });
});

describe("apiFetch in-flight GET coalescing", () => {
  it("issues a single network request for two concurrent GETs to the same path", async () => {
    const fetchSpy = mockFetch({ result: 1 });

    const [a, b] = await Promise.all([
      apiFetch<{ result: number }>("/qualitative/workspaces/x/results"),
      apiFetch<{ result: number }>("/qualitative/workspaces/x/results"),
    ]);

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(a).toEqual({ result: 1 });
    expect(b).toEqual({ result: 1 });
  });

  it("coalesces five-way GET fan-out into a single request", async () => {
    const fetchSpy = mockFetch({ ok: true });

    await Promise.all(Array.from({ length: 5 }, () => apiFetch("/notes")));

    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it("treats different query strings as independent requests", async () => {
    const fetchSpy = mockFetch({ items: [] });

    await Promise.all([
      apiFetch("/documents?include_removed=true"),
      apiFetch("/documents?include_removed=false"),
    ]);

    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it("evicts the cached promise after settle so a follow-up GET issues a fresh request", async () => {
    const fetchSpy = mockFetch({ v: 1 });

    await apiFetch("/folders");
    await apiFetch("/folders");

    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it("does NOT coalesce non-GET requests (POST creates two distinct intents)", async () => {
    const fetchSpy = mockFetch({ created: true });

    await Promise.all([
      apiFetch("/notes", {
        method: "POST",
        body: JSON.stringify({ text: "first" }),
      }),
      apiFetch("/notes", {
        method: "POST",
        body: JSON.stringify({ text: "second" }),
      }),
    ]);

    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it("rejects all followers when the underlying GET fails", async () => {
    const fetchSpy = vi.fn(async () => {
      return new Response(JSON.stringify({ detail: "boom" }), {
        status: 500,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchSpy);

    const results = await Promise.allSettled([
      apiFetch("/results"),
      apiFetch("/results"),
      apiFetch("/results"),
    ]);

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(results.every((r) => r.status === "rejected")).toBe(true);
  });

  it("formats FastAPI validation details without object-string noise", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        return new Response(
          JSON.stringify({
            detail: [
              {
                type: "missing",
                loc: ["query", "project_id"],
                msg: "Field required",
              },
            ],
          }),
          {
            status: 422,
            headers: { "Content-Type": "application/json" },
          },
        );
      }),
    );

    await expect(apiFetch("/admin/pipelines/runs")).rejects.toMatchObject({
      status: 422,
      message: "project_id: Field required",
      detail: "project_id: Field required",
    } satisfies Partial<ApiRequestError>);
  });
});
