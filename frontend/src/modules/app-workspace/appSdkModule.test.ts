import { describe, expect, it } from "vitest";
import { APP_SDK_MODULE_SOURCE, APP_SDK_SHARED_MODULES } from "./appSdkModule";

// A runtime import or re-export of a sibling SDK file (`./entity_evidence.js`).
// Type-only imports are left out because esbuild erases them.
const SIBLING_IMPORT = /^(?:import|export)\s+(?!type\b)[^;]*?\bfrom\s+"\.\/([a-z_]+)\.js"/gm;

function siblingModules(source: string): string[] {
  return [...source.matchAll(SIBLING_IMPORT)].map(
    (match) => `@lodge/sdk/${match[1].replaceAll("_", "-")}`,
  );
}

describe("App Workspace SDK module manifest", () => {
  it("serves every SDK file that a served SDK module imports", () => {
    const sources: Record<string, string> = {
      "@lodge/sdk": APP_SDK_MODULE_SOURCE,
      ...APP_SDK_SHARED_MODULES,
    };
    const missing = Object.entries(sources).flatMap(([module, source]) =>
      siblingModules(source)
        .filter((sibling) => !Object.hasOwn(APP_SDK_SHARED_MODULES, sibling))
        .map((sibling) => `${module} imports ${sibling}`),
    );
    expect(missing).toEqual([]);
  });

  it("serves the evidence writes that operations imports", () => {
    expect(siblingModules(APP_SDK_SHARED_MODULES["@lodge/sdk/operations"])).toContain(
      "@lodge/sdk/entity-evidence",
    );
    expect(Object.hasOwn(APP_SDK_SHARED_MODULES, "@lodge/sdk/entity-evidence")).toBe(true);
  });
});
