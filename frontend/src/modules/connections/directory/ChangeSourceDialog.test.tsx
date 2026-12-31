// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";

const harness = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch: harness.apiFetch }));

import type { ConnectorTypeSpec } from "@/api/types";
import { mount } from "@/components/ui/__tests__/mount";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import type { ProjectConnection } from "../useProjectConnections";
import { ChangeSourceDialog } from "./ChangeSourceDialog";
import { editableConfig, hasChangeableSettings } from "./changeSource";

const SLACK = {
  connector_type: "slack",
  display_name: "Slack",
  config_schema: {
    type: "object",
    required: ["workspace_id", "channel_ids"],
    properties: {
      workspace_id: { type: "string", title: "Workspace ID" },
      channel_ids: { type: "array", title: "Channels", items: { type: "string" } },
    },
  },
  fixed_settings: ["workspace_id"],
} as unknown as ConnectorTypeSpec;

const DATABASE = {
  connector_type: "managed_postgres",
  display_name: "Postgres",
  config_schema: {
    type: "object",
    properties: {
      endpoint: { type: "string", title: "Endpoint" },
      table: { type: "string", title: "Table" },
    },
  },
  fixed_settings: ["endpoint"],
} as unknown as ConnectorTypeSpec;

const ACCOUNT = {
  id: "a1",
  status: "active",
  is_owner: true,
  resource_config: { workspace_id: "T1", channel_ids: ["C1"] },
} as unknown as ConnectedAccount;

async function open(
  spec: ConnectorTypeSpec,
  config: Record<string, unknown>,
  account?: ConnectedAccount,
) {
  await mount(
    <ChangeSourceDialog
      source={{ id: "s1", display_name: "Mine", config_json: config } as unknown as ProjectConnection}
      account={account}
      spec={spec}
      projectId="p1"
      onClose={vi.fn()}
      onSaved={vi.fn()}
    />,
  );
  await act(async () => {});
}

const saveButton = () =>
  [...document.querySelectorAll("button")].find((b) => b.textContent === "Save") as HTMLButtonElement;
const saved = () => {
  const call = harness.apiFetch.mock.calls.find(([, init]) => init?.method === "PATCH");
  return call ? JSON.parse(call[1].body).config_json : null;
};

describe("ChangeSourceDialog", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
    harness.apiFetch.mockReset();
    harness.apiFetch.mockImplementation(async (path: string) =>
      path.includes("/resources")
        ? {
            items: [
              { id: "C1", name: "first", kind: "channel", selectable: true },
              { id: "C2", name: "added-later", kind: "channel", selectable: true },
              { id: "C3", name: "not-invited", kind: "channel", selectable: false },
            ],
            cursor: null,
          }
        : {},
    );
  });

  it("lists channels added after setup and says how to unlock the rest", async () => {
    await open(SLACK, { workspace_id: "T1", channel_ids: ["C1"] }, ACCOUNT);

    const box = document.querySelector<HTMLInputElement>('input[aria-label="Sync added-later"]');
    expect(box).toBeTruthy();
    expect(document.body.textContent).toContain("/invite @Lodge");
    expect(document.body.textContent).not.toContain("Everything this login can see");
    expect(document.body.textContent).not.toContain("Workspace ID");
    await act(async () => box?.click());
    await act(async () => saveButton().click());
    expect(saved()).toMatchObject({ workspace_id: "T1", channel_ids: ["C1", "C2"] });
  });

  it("does not save with every channel unticked", async () => {
    await open(SLACK, { workspace_id: "T1", channel_ids: ["C1"] }, ACCOUNT);
    const box = document.querySelector<HTMLInputElement>('input[aria-label="Sync first"]');
    await act(async () => box?.click());
    expect(saveButton().disabled).toBe(true);
  });

  it("opens the settings of a connection that has no list to pick from", async () => {
    await open(DATABASE, { endpoint: "db.example.com", table: "orders" });
    expect(document.body.textContent).toContain("Table");
    expect(document.body.textContent).not.toContain("Endpoint");
    await act(async () => saveButton().click());
    expect(saved()).toEqual({ endpoint: "db.example.com", table: "orders" });
  });

  it("knows which types have something to change", () => {
    expect(hasChangeableSettings(DATABASE)).toBe(true);
    expect(
      hasChangeableSettings({ ...DATABASE, fixed_settings: ["endpoint", "table"] }),
    ).toBe(false);
  });

  it("turns an old single Drive folder into a list that can grow", () => {
    const drive = {
      connector_type: "google_drive",
      config_schema: { type: "object", properties: { folder_id: {}, folder_ids: {} } },
    } as unknown as ConnectorTypeSpec;
    expect(editableConfig(drive, { folder_id: "f1" }, true)).toEqual({ folder_ids: ["f1"] });
    expect(editableConfig(drive, { folder_ids: ["f2"] }, true)).toEqual({ folder_ids: ["f2"] });
  });

  it("leaves out saved settings the type no longer has", () => {
    const saved = { table: "orders", retired: 1, resource_labels: { a: "A" } };
    expect(editableConfig(DATABASE, saved, false)).toEqual({ table: "orders" });
    expect(editableConfig(DATABASE, saved, true)).toEqual({
      table: "orders",
      resource_labels: { a: "A" },
    });
  });
});
