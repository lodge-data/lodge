import { describe, expect, it } from "vitest";

import type { WorkspaceMaterializationTarget } from "@/modules/workspace/manifestApi";
import {
  defaultMaterializationTarget,
  materializationModeLabel,
  normalizeMaterializationMode,
  workspaceMaterializationPath,
} from "@/modules/workspace/materializationApi";

const registryTarget: WorkspaceMaterializationTarget = {
  asset_kind: "document",
  modes: ["create_asset"],
  default_mode: "create_asset",
  label: "Document",
  description: null,
  registry_materializer: true,
};

const unwiredTarget: WorkspaceMaterializationTarget = {
  asset_kind: "datatable",
  modes: ["commit_existing"],
  default_mode: "commit_existing",
  label: "DataTable",
  description: null,
  registry_materializer: false,
};

describe("workspace materialization API helpers", () => {
  it("builds the registry materialization path with encoded identifiers", () => {
    expect(workspaceMaterializationPath("document_workspace", "abc/123")).toBe(
      "/workspaces/document_workspace/abc%2F123/materialize",
    );
  });

  it("uses only registry-backed materialization targets", () => {
    expect(defaultMaterializationTarget([unwiredTarget, registryTarget])).toBe(
      registryTarget,
    );
    expect(defaultMaterializationTarget([unwiredTarget])).toBeNull();
  });

  it("labels materialization modes", () => {
    expect(materializationModeLabel("create_asset")).toBe("New asset");
    expect(materializationModeLabel("commit_existing")).toBe("New commit");
    expect(normalizeMaterializationMode("surprise")).toBe("commit_existing");
  });
});
