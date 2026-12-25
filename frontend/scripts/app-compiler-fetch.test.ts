import { describe, expect, it, vi } from "vitest";
import { restrictedCompilerFetch } from "./app-compiler-fetch";

describe("server app compiler dependency fetch", () => {
  it("rejects a redirect to a private address before contacting it", async () => {
    const upstream = vi.fn(async () => new Response(null, {
      status: 302, headers: { location: "http://127.0.0.1:8000/private" },
    }));
    await expect(restrictedCompilerFetch(upstream)("https://esm.sh/react"))
      .rejects.toThrow("restricted to https://esm.sh");
    expect(upstream).toHaveBeenCalledTimes(1);
    expect(upstream.mock.calls[0]?.[1]).toMatchObject({ redirect: "manual" });
  });

  it("follows a same-origin redirect without forwarding credentials", async () => {
    const upstream = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(null, { status: 302, headers: { location: "/react@19" } }))
      .mockResolvedValueOnce(new Response("export {};", { status: 200 }));
    const response = await restrictedCompilerFetch(upstream)("https://esm.sh/react", { credentials: "omit" });
    expect(await response.text()).toBe("export {};");
    expect(String(upstream.mock.calls[1]?.[0])).toBe("https://esm.sh/react@19");
    expect(upstream.mock.calls[1]?.[1]).toMatchObject({ credentials: "omit", redirect: "manual" });
  });

  it("follows same-origin redirects and stops redirect loops", async () => {
    const upstream = vi.fn(async () => new Response(null, {
      status: 302, headers: { location: "/react" },
    }));
    await expect(restrictedCompilerFetch(upstream)("https://esm.sh/react"))
      .rejects.toThrow("redirect limit");
    expect(upstream).toHaveBeenCalledTimes(6);
  });

  it("rejects a foreign starting origin without making a request", async () => {
    const upstream = vi.fn<typeof fetch>();
    await expect(restrictedCompilerFetch(upstream)("https://example.com/file.js"))
      .rejects.toThrow("restricted to https://esm.sh");
    expect(upstream).not.toHaveBeenCalled();
  });
});
