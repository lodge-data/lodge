// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";

import { setViewAs } from "@/api/viewAs";
import { viewAsSomeone } from "@/api/viewAsTestSession";

const realtime = vi.hoisted(() => ({
  createAssetRealtimeSession: vi.fn(),
}));
vi.mock("@/modules/realtime/client", () => realtime);
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "admin", display_name: "Admin" } }),
}));
import { useSpreadsheetPresence } from "./useSpreadsheetPresence";
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let presence: ReturnType<typeof useSpreadsheetPresence>["state"];
function Harness() {
  presence = useSpreadsheetPresence("workspace").state;
  return null;
}

afterEach(() => setViewAs(null));

it("joins no collaboration session while viewing as someone", async () => {
  viewAsSomeone();
  const root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Harness />));
  expect(realtime.createAssetRealtimeSession).not.toHaveBeenCalled();
  expect(presence).toMatchObject({ synced: true, error: null, status: "idle" });
  const doc = presence.document;
  expect(doc).not.toBeNull();
  await act(async () => root.unmount());
  expect(doc!.isDestroyed).toBe(true);
});
