// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";

import { mount } from "@/components/ui/__tests__/mount";
import type {
  AdminConnector,
  ManagedPipelineDefinition,
  ManagedPipelineNodeRead,
} from "../api";
import { useConnectorInspectorData } from "./useConnectorInspectorData";

const getAdminConnector = vi.hoisted(() => vi.fn());

vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api")>()),
  getAdminConnector,
  getConnectorTypeSpec: vi.fn(() => new Promise(() => {})),
}));
vi.mock("@/modules/transforms/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/modules/transforms/api")>()),
  fetchProjectDataTables: vi.fn(async () => []),
}));

const node = {
  node_key: "drive",
  node_type: "connector_sync",
  config: { connector_id: "c1" },
} as unknown as ManagedPipelineNodeRead;
const definition = {
  project_id: "p1",
  nodes: [node],
  edges: [],
} as unknown as ManagedPipelineDefinition;

function connector(lastSyncAt: string): AdminConnector {
  return {
    id: "c1",
    connector_type: "google_drive",
    config_json: {},
    last_sync_at: lastSyncAt,
  } as unknown as AdminConnector;
}

let shown: AdminConnector | null = null;

function Probe({ runCompletedAt }: { runCompletedAt: string | null }) {
  shown = useConnectorInspectorData({
    open: true,
    nodeConfig: node.config,
    graphNodesByKey: new Map(),
    definition,
    node,
    displayName: "Google Drive",
    availableConnectors: [],
    runCompletedAt,
  }).connector;
  return null;
}

describe("connector inspector sync status", () => {
  it("reloads the connector when the step's run finishes", async () => {
    getAdminConnector.mockResolvedValueOnce(connector("2026-10-30T02:41:38Z"));
    const view = await mount(<Probe runCompletedAt={null} />);
    expect(shown?.last_sync_at).toBe("2026-10-30T02:41:38Z");

    getAdminConnector.mockResolvedValueOnce(connector("2026-10-30T13:39:54Z"));
    await view.rerender(<Probe runCompletedAt="2026-10-30T13:39:57Z" />);
    expect(shown?.last_sync_at).toBe("2026-10-30T13:39:54Z");
    expect(getAdminConnector).toHaveBeenCalledTimes(2);
  });
});
