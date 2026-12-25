// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { apiFetch, apiFetchArrayBuffer, apiFetchStream, setApiFetchTransport } from "./client";

afterEach(() => { setApiFetchTransport(null); vi.unstubAllGlobals(); });

it.each(["json", "stream", "binary"])("never refreshes cookies after a host-managed %s request returns 401, even after detach", async (kind) => {
  const native = vi.fn();
  vi.stubGlobal("fetch", native);
  const hosted = vi.fn(async () => {
    setApiFetchTransport(null);
    return Response.json({ detail: "Sign in" }, { status: 401 });
  });
  setApiFetchTransport(hosted);
  const path = "/ontology/operation-runs/run/execute";
  if (kind === "stream") {
    expect((await apiFetchStream(path, { method: "POST" })).status).toBe(401);
  } else {
    const request = kind === "json" ? apiFetch : apiFetchArrayBuffer;
    await expect(request(path, { method: "POST" })).rejects.toMatchObject({ status: 401 });
  }
  expect(hosted).toHaveBeenCalledExactlyOnceWith(path, expect.objectContaining({ method: "POST" }));
  expect(native).not.toHaveBeenCalled();
});

it("retains ordinary native cookie refresh", async () => {
  const native = vi.fn().mockResolvedValueOnce(Response.json({}, { status: 401 }))
    .mockResolvedValueOnce(Response.json({}))
    .mockResolvedValueOnce(Response.json({ ok: true }));
  vi.stubGlobal("fetch", native);
  expect(await apiFetch("/ordinary-native-read")).toEqual({ ok: true });
  expect(native.mock.calls.map(([path]) => path)).toEqual([
    "/api/ordinary-native-read", "/api/auth/refresh", "/api/ordinary-native-read",
  ]);
});
