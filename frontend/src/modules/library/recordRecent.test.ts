// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";

import { setViewAs } from "@/api/viewAs";
import { viewAsSomeone } from "@/api/viewAsTestSession";

const client = vi.hoisted(() => ({ apiFetch: vi.fn(async () => undefined) }));
vi.mock("@/api/client", async (actual) => ({
  ...(await actual<typeof import("@/api/client")>()),
  apiFetch: client.apiFetch,
}));
import { libraryApi } from "./api";
import type { ItemRef } from "./types";

const ITEM: ItemRef = { type: "document", id: "d" };

afterEach(() => {
  setViewAs(null);
  vi.clearAllMocks();
});

it("records an opened item as recent", async () => {
  await libraryApi.recordRecent("p", ITEM);
  expect(client.apiFetch).toHaveBeenCalledOnce();
  expect(client.apiFetch.mock.calls[0]).toContain(
    "/projects/p/library/recents",
  );
});

it("records nothing while viewing as someone", async () => {
  viewAsSomeone();
  await libraryApi.recordRecent("p", ITEM);
  expect(client.apiFetch).not.toHaveBeenCalled();
});
