// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";

const harness = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch: harness.apiFetch }));
vi.mock("@/modules/admin/connectors/ConnectorLogo", () => ({ ConnectorLogo: () => null }));
vi.mock("@/providers/ConfirmProvider", () => ({ useConfirm: () => vi.fn() }));
vi.mock("./CapabilityPanel", () => ({ CapabilityPanel: () => null }));
vi.mock("./PipelinesUsingConnection", () => ({ ConnectionUsedBy: () => null }));
vi.mock("../SyncWarnings", () => ({ SyncWarnings: () => null }));

import { mount } from "@/components/ui/__tests__/mount";
import type { ConnectorTypeSpec } from "@/api/types";
import type { ProjectConnection, ProjectConnectionsData } from "../useProjectConnections";
import { SourceDetailView } from "./SourceDetailView";

const SPEC = {
  connector_type: "google_drive",
  display_name: "Google Drive",
  features: {},
  config_schema: {},
  credentials_schema: {},
  write_record_types: [],
} as unknown as ConnectorTypeSpec;

function source(
  config: Record<string, unknown>,
  readsOnly: string[] = [],
): ProjectConnection {
  return {
    id: "c1",
    account_id: "a1",
    connector_type: "google_drive",
    display_name: "Acme shared source sheets",
    status: "active",
    consecutive_failures: 0,
    last_error_kind: null,
    last_sync_at: null,
    config_json: config,
    reads_only_file_ids: readsOnly,
  };
}

const DATA = {
  connections: [],
  accounts: [],
  shareHints: [],
  typeNames: { google_drive: "Google Drive" },
  types: [SPEC],
  supportedActions: {},
  policy: {},
  canShareTenant: false,
} as unknown as ProjectConnectionsData;

async function render(
  config: Record<string, unknown>,
  readsOnly: string[] = [],
  shown: Partial<{ source: ProjectConnection; spec: ConnectorTypeSpec }> = {},
) {
  const noop = vi.fn();
  const { host } = await mount(
    <SourceDetailView
      source={shown.source ?? source(config, readsOnly)}
      spec={shown.spec ?? SPEC}
      data={DATA}
      projectId="proj"
      projectNames={new Map()}
      onBack={noop}
      onChanged={noop}
      onSignInDetails={noop}
      onFinishSetup={noop}
      onOpenAccount={noop}
      onConnectNew={noop}
      onAskTeammate={noop}
    />,
  );
  await act(async () => {});
  return host;
}

describe("SourceDetailView: what it syncs", () => {
  beforeEach(() => {
    harness.apiFetch.mockReset();
    harness.apiFetch.mockResolvedValue({ paths: {} });
  });

  const OVERRIDES = {
    ingest_overrides: { sources: { s1: { spreadsheets: "tables" } }, folders: {} },
  };

  it("says a source narrowed to files reads only those files", async () => {
    const host = await render(
      { ...OVERRIDES, resource_labels: { s1: "SITE WORK LOG.xlsx" } },
      ["s1"],
    );
    expect(host.textContent).not.toContain("Syncing everything");
    expect(host.textContent).toContain("Syncing 1 file. Nothing else in Google Drive is read.");
    expect(host.textContent).toContain("SITE WORK LOG.xlsx");
  });

  it("looks up only this source's items", async () => {
    await render(OVERRIDES, ["s1"]);
    const lookups = harness.apiFetch.mock.calls
      .map((call) => String(call[0]))
      .filter((path) => path.startsWith("/connectors/accounts/"));
    expect(lookups).toEqual(["/connectors/accounts/a1/paths?project_id=proj&connector_id=c1"]);
  });

  it("says when the files' names could not be looked up", async () => {
    harness.apiFetch.mockRejectedValue(new Error("Could not look up these items' names."));
    const host = await render(OVERRIDES, ["s1"]);
    expect(host.querySelector('[role="alert"]')?.textContent).toContain(
      "Couldn’t verify the selected items",
    );
  });

  it("still says it syncs everything when nothing narrows it", async () => {
    const host = await render({});
    expect(host.textContent).toContain("Syncing everything this Google Drive login can see.");
  });

  it("lets a type this page has never heard of be changed", async () => {
    const connector_type = "added_next_year";
    const host = await render({}, [], {
      source: { ...source({ feed: "a" }), connector_type, account_id: null },
      spec: {
        ...SPEC,
        connector_type,
        config_schema: { type: "object", properties: { feed: { type: "string" } } },
      } as unknown as ConnectorTypeSpec,
    });
    const change = [...host.querySelectorAll("button")].find(
      (button) => button.textContent === "Change settings",
    );
    expect(change?.disabled).toBe(false);
  });
});
