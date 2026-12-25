// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";

import type { AdminConnector } from "@/api/types";
import { mount } from "@/components/ui/__tests__/mount";
import { ConnectorInspectorUnconfiguredSection } from "./ConnectorInspectorUnconfiguredSection";

const drive = {
  id: "c1",
  display_name: "Google Drive",
  connector_type: "google_drive",
  project_id: "p1",
} as AdminConnector;

function render(existing: AdminConnector[]) {
  const onCreateConnector = vi.fn();
  return mount(
    <ConnectorInspectorUnconfiguredSection
      shellLabel="Google Drive"
      compatibleExistingConnectors={existing}
      existingConnectorId={existing[0]?.id ?? ""}
      onExistingConnectorIdChange={() => {}}
      savingExistingConnector={false}
      onUseExistingConnector={() => {}}
      onCreateConnector={onCreateConnector}
      connectAccountButton={<button type="button">Connect account</button>}
      shellConnectorType="google_drive"
    />,
  );
}

function buttons(host: HTMLElement) {
  return [...host.querySelectorAll("button")].map((button) => button.textContent);
}

describe("ConnectorInspectorUnconfiguredSection", () => {
  it("leads with the project's existing connection", async () => {
    const { host } = await render([drive]);

    expect(buttons(host)).toEqual(["Use connection", "Connect account"]);
    const use = [...host.querySelectorAll("button")].find(
      (button) => button.textContent === "Use connection",
    );
    // The filled primary button, not the outline one both paths used to share.
    expect(use?.className).toContain("bg-primary");
  });

  it("offers one way to add a new account", async () => {
    const { host } = await render([]);

    expect(buttons(host)).toEqual(["Connect account"]);
  });
});
