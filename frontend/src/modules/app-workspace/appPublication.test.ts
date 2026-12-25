import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.fn();
const fetchAppWorkspace = vi.fn();
const compileAppSource = vi.fn();

vi.mock("@/api/client", () => ({ apiFetch: (...args: unknown[]) => apiFetch(...args) }));
vi.mock("./api", () => ({
  fetchAppWorkspace: (...args: unknown[]) => fetchAppWorkspace(...args),
}));
vi.mock("./appCompiler", () => ({
  compileAppSource: (...args: unknown[]) => compileAppSource(...args),
}));

import { buildAndPublishPublicApp, publicAppLink } from "./appPublication";

describe("app publication", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    fetchAppWorkspace.mockReset();
    compileAppSource.mockReset();
  });

  it("builds the saved revision and files the bundle under that revision", async () => {
    fetchAppWorkspace.mockResolvedValue({
      id: "w1",
      revision: 7,
      source_files: { "src/App.tsx": "export default 1" },
      dependencies: { react: "18.3.1" },
    });
    compileAppSource.mockResolvedValue({
      javascript: "export default 1;",
      css: ".a{}",
      warnings: [],
    });
    apiFetch.mockResolvedValue({ publication: null, can_manage: true });
    const theme = { mode: "light" as const, tone: "neutral" as const, tokens: {} };

    await buildAndPublishPublicApp("w1", theme);

    expect(compileAppSource).toHaveBeenCalledWith(
      { "src/App.tsx": "export default 1" },
      { react: "18.3.1" },
    );
    const [path, init] = apiFetch.mock.calls[0] as [string, RequestInit];
    expect(path).toBe("/app-workspaces/w1/publication");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      revision: 7,
      javascript: "export default 1;",
      css: ".a{}",
      theme,
    });
  });

  it("does not publish when the build fails", async () => {
    fetchAppWorkspace.mockResolvedValue({
      id: "w1",
      revision: 2,
      source_files: {},
      dependencies: {},
    });
    compileAppSource.mockRejectedValue(new Error("App build failed."));
    const theme = { mode: "dark" as const, tone: "warm" as const, tokens: {} };
    await expect(buildAndPublishPublicApp("w1", theme)).rejects.toThrow(
      "App build failed.",
    );
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("links to the public page", () => {
    expect(publicAppLink("exapp_x", "https://lodge.test")).toBe(
      "https://lodge.test/a/exapp_x",
    );
  });
});
