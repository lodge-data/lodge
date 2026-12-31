import { describe, expect, it, vi } from "vitest";
import {
  loadAndCompileAppWorkspace,
  saveAndCompileAppWorkspace,
} from "./appIdeRun";

const savedWorkspace = {
  id: "app-1",
  project_id: "project-1",
  name: "App",
  description: null,
  source_files: {
    "src/main.tsx": "import './feature';",
    "src/feature.tsx": "export const feature = 'saved session';",
  },
  source_directories: ["src"],
  dependencies: { react: "19.2.5" },
  revision: 7,
};

describe("saveAndCompileAppWorkspace", () => {
  it("saves first and compiles the exact full returned workspace", async () => {
    const order: string[] = [];
    const save = vi.fn(async () => {
      order.push("save");
      return savedWorkspace;
    });
    const compile = vi.fn(async () => {
      order.push("compile");
      return { javascript: "export {};", css: "", warnings: [] };
    });

    await saveAndCompileAppWorkspace({ save, compile });

    expect(order).toEqual(["save", "compile"]);
    expect(compile).toHaveBeenCalledWith(
      savedWorkspace.source_files,
      savedWorkspace.dependencies,
    );
  });

  it("does not compile when saving fails or conflicts", async () => {
    const compile = vi.fn();
    await expect(
      saveAndCompileAppWorkspace({
        save: async () => null,
        compile,
      }),
    ).resolves.toBeNull();
    expect(compile).not.toHaveBeenCalled();
  });

  it("does not compile a snapshot invalidated before the build starts", async () => {
    const compile = vi.fn();
    await expect(
      saveAndCompileAppWorkspace({
        save: async () => savedWorkspace,
        compile,
        onSaved: () => false,
      }),
    ).resolves.toBeNull();
    expect(compile).not.toHaveBeenCalled();
  });
});

describe("loadAndCompileAppWorkspace", () => {
  it("compiles the latest saved revision when no exact revision was requested", async () => {
    const compile = vi.fn(async () => ({ javascript: "export {};", css: "", warnings: [] }));
    const compiled = await loadAndCompileAppWorkspace({
      load: async () => savedWorkspace,
      compile,
    });
    expect(compiled?.workspace.revision).toBe(7);
    expect(compile).toHaveBeenCalledWith(savedWorkspace.source_files, savedWorkspace.dependencies);
  });

  it("loads and compiles the exact revision requested by the agent", async () => {
    const compile = vi.fn(async () => ({
      javascript: "export {};",
      css: "",
      warnings: [],
    }));

    const compiled = await loadAndCompileAppWorkspace({
      expectedRevision: 7,
      load: async () => savedWorkspace,
      compile,
    });

    expect(compiled?.workspace).toBe(savedWorkspace);
    expect(compile).toHaveBeenCalledWith(
      savedWorkspace.source_files,
      savedWorkspace.dependencies,
    );
  });

  it("compiles a newer save than the one asked for", async () => {
    const compile = vi.fn();
    const compiled = await loadAndCompileAppWorkspace({
      expectedRevision: 6,
      load: async () => savedWorkspace,
      compile,
    });
    expect(compiled?.workspace.revision).toBe(7);
    expect(compile).toHaveBeenCalledOnce();
  });

  it("refuses to compile an older revision than the one asked for", async () => {
    const compile = vi.fn();

    await expect(
      loadAndCompileAppWorkspace({
        expectedRevision: 8,
        load: async () => savedWorkspace,
        compile,
      }),
    ).rejects.toThrow("revision conflict: expected 8, current 7");
    expect(compile).not.toHaveBeenCalled();
  });
});
