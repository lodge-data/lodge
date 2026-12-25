// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";

import { setViewAs } from "@/api/viewAs";
import { viewAsSomeone } from "@/api/viewAsTestSession";

const api = vi.hoisted(() => ({ createTransformRealtimeSession: vi.fn() }));
vi.mock("./api", () => api);
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "admin", display_name: "Admin" } }),
}));
import { useTransformRealtimeSource } from "./useTransformRealtimeSource";
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let source: ReturnType<typeof useTransformRealtimeSource>;
function Harness() {
  source = useTransformRealtimeSource({
    transformId: "transform",
    initialSource: "select 1",
    readOnly: true,
  });
  return null;
}

afterEach(() => setViewAs(null));

it("shows the saved source and joins no session while viewing as someone", async () => {
  viewAsSomeone();
  const root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Harness />));
  expect(api.createTransformRealtimeSession).not.toHaveBeenCalled();
  expect(source).toMatchObject({
    status: "idle",
    source: "select 1",
    error: null,
  });
  await act(async () => root.unmount());
});
