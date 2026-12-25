import { beforeEach, describe, expect, it, vi } from "vitest";
import { guestsApiForTenant } from "./adminGuestsApi";

const request = vi.hoisted(() =>
  vi.fn<(path: string, init?: RequestInit) => Promise<unknown>>(async () => ({
    items: [],
  })),
);
vi.mock("@/api/client", () => ({ apiFetch: request }));

describe("guest administrator requests", () => {
  beforeEach(() => request.mockClear());

  it("binds reads and mutations to the explicitly selected tenant", async () => {
    const api = guestsApiForTenant("tenant-a");
    await api.list({ q: "Alice" });
    await api.suspend("guest-a", "review");
    await guestsApiForTenant("tenant-b").get("guest-b");
    const tenants = request.mock.calls.map(([, init]) =>
      new Headers((init as RequestInit).headers).get("X-Tenant-Id"),
    );
    expect(tenants).toEqual(["tenant-a", "tenant-a", "tenant-b"]);
  });

  it("uses the ordinary entity page with a project query for record matching", async () => {
    await guestsApiForTenant("tenant-a").searchRecords(
      "project-a",
      "Ada & team",
    );
    expect(request.mock.calls[0]?.[0]).toBe(
      "/ontology/entities/page?project_id=project-a&view=summary&limit=8&search=Ada%20%26%20team",
    );
  });
});
