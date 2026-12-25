// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";
import { useGeoEntityIcons } from "./useGeoEntityIcons";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));

function Probe({ scopeKey }: { scopeKey: string }) {
  const { colors } = useGeoEntityIcons({ projectId: "project", enabled: true, scopeKey });
  return <output>{colors.get("facility") ?? "none"}</output>;
}

describe("entity type presentation scope", () => {
  afterEach(() => vi.resetAllMocks());

  it("drops the previous branch colors while loading the new branch", async () => {
    let resolveBranch!: (value: unknown) => void;
    vi.mocked(apiFetch)
      .mockResolvedValueOnce([{ name: "facility", color: "#1267ab" }])
      .mockImplementationOnce(() => new Promise((resolve) => { resolveBranch = resolve; }));
    const host = document.createElement("div");
    document.body.append(host);
    const root = createRoot(host);
    try {
      await act(async () => { root.render(<Probe scopeKey="main" />); });
      expect(host.textContent).toBe("#1267ab");
      await act(async () => { root.render(<Probe scopeKey="branch" />); });
      expect(host.textContent).toBe("none");
      await act(async () => { resolveBranch([{ name: "facility", color: "#15aa55" }]); });
      expect(host.textContent).toBe("#15aa55");
    } finally {
      await act(async () => { root.unmount(); });
      host.remove();
    }
  });

  it("does not apply a late response from the previous branch", async () => {
    let resolveMain!: (value: unknown) => void;
    vi.mocked(apiFetch)
      .mockImplementationOnce(() => new Promise((resolve) => { resolveMain = resolve; }))
      .mockResolvedValueOnce([{ name: "facility", color: "#15aa55" }]);
    const host = document.createElement("div");
    document.body.append(host);
    const root = createRoot(host);
    try {
      await act(async () => { root.render(<Probe scopeKey="main" />); });
      await act(async () => { root.render(<Probe scopeKey="branch" />); });
      expect(host.textContent).toBe("#15aa55");
      await act(async () => { resolveMain([{ name: "facility", color: "#1267ab" }]); });
      expect(host.textContent).toBe("#15aa55");
    } finally {
      await act(async () => { root.unmount(); });
      host.remove();
    }
  });
});
