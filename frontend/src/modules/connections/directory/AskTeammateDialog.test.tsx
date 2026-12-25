// @vitest-environment jsdom
import { act } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const harness = vi.hoisted(() => ({
  apiFetch: vi.fn(),
}));
vi.mock("@/api/client", () => ({ apiFetch: harness.apiFetch }));
vi.mock("@/modules/admin/connectors/ConnectorLogo", () => ({
  ConnectorLogo: () => null,
}));

import type { ConnectorTypeSpec } from "@/api/types";
import { click, mount } from "@/components/ui/__tests__/mount";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import type {
  ProjectConnection,
  ProjectConnectionsData,
} from "../useProjectConnections";
import { AskTeammateDialog } from "./AskTeammateDialog";

const drive = {
  connector_type: "google_drive",
  display_name: "Google Drive",
  supports_oauth: true,
  credentials_schema: { properties: {} },
} as unknown as ConnectorTypeSpec;
const publicFeed = {
  connector_type: "public_feed",
  display_name: "Public feed",
  supports_oauth: false,
  credentials_schema: { properties: {} },
} as unknown as ConnectorTypeSpec;

function account(id: string, ownerId: string, ownerName: string) {
  return {
    id,
    display_name: `Drive ${id}`,
    connector_type: "google_drive",
    status: "active",
    is_owner: ownerId === "me",
    owner_user_id: ownerId,
    owner_name: ownerName,
    resource_config: {},
    audience: "projects",
    project_ids: ["p1"],
    allowed_actions: ["read"],
    background_enabled: true,
  } as ConnectedAccount;
}

function source(
  id: string,
  connectorType: string,
  accountId: string | null,
): ProjectConnection {
  return {
    id,
    account_id: accountId,
    connector_type: connectorType,
    display_name: `Source ${id}`,
    status: "active",
    consecutive_failures: 0,
    last_error_kind: null,
    last_sync_at: null,
  };
}

function data(): ProjectConnectionsData {
  return {
    connections: [
      source("s1", "google_drive", "mine"),
      source("s2", "google_drive", "mine"),
      source("s3", "google_drive", "infos"),
      source("s4", "public_feed", null),
    ],
    accounts: [account("mine", "me", "You"), account("infos", "u-info", "Info")],
    shareHints: [],
    typeNames: {},
    types: [drive, publicFeed],
    supportedActions: {},
    policy: {} as ProjectConnectionsData["policy"],
    canShareTenant: false,
  };
}

const teammates = [
  { id: "u-info", name: "Info", email: "info@example.com" },
  { id: "u-sam", name: null, email: "sam@example.com" },
];

const dialog = () => document.body.querySelector<HTMLElement>("[role=dialog]")!;
const button = (label: string) =>
  [...dialog().querySelectorAll("button")].find(
    (item) => item.textContent === label,
  );
const checkboxes = () =>
  [...dialog().querySelectorAll<HTMLInputElement>("input[type=checkbox]")];

async function choose(personId: string) {
  const select = dialog().querySelector<HTMLSelectElement>("select")!;
  const setter = Object.getOwnPropertyDescriptor(
    HTMLSelectElement.prototype,
    "value",
  )?.set;
  await act(async () => {
    setter?.call(select, personId);
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

async function open(
  initialSelected = ["s1", "s2", "s3"],
  ready = () => expect(dialog().querySelector("select")?.disabled).toBe(false),
) {
  const onClose = vi.fn();
  const onSent = vi.fn();
  await mount(
    <AskTeammateDialog
      projectId="p1"
      data={data()}
      specs={new Map([drive, publicFeed].map((spec) => [spec.connector_type, spec]))}
      initialSelected={initialSelected}
      onClose={onClose}
      onSent={onSent}
    />,
  );
  await vi.waitFor(ready);
  return { onClose, onSent };
}

describe("asking a teammate to sign in", () => {
  beforeEach(() => {
    harness.apiFetch.mockReset();
  });

  it("lists only sources that use a login and waits for a teammate", async () => {
    harness.apiFetch.mockResolvedValueOnce(teammates);
    await open();
    expect(harness.apiFetch).toHaveBeenCalledWith(
      "/connectors/login-requests/teammates?project_id=p1",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    expect(dialog().textContent).toContain("Source s1");
    expect(dialog().textContent).not.toContain("Source s4");
    expect(
      [...dialog().querySelectorAll("option")].map((item) => item.textContent),
    ).toEqual(["Choose a teammate", "Info (info@example.com)", "sam@example.com"]);
    expect(button("Ask for 3 sources")?.disabled).toBe(true);
  });

  it("leaves out sources already on the teammate's login and sends the rest", async () => {
    harness.apiFetch.mockResolvedValueOnce(teammates);
    const { onClose, onSent } = await open();
    await choose("u-info");
    expect(dialog().textContent).toContain("Already uses their login");
    expect(checkboxes().map((box) => [box.checked, box.disabled])).toEqual([
      [true, false],
      [true, false],
      [false, true],
    ]);
    harness.apiFetch.mockResolvedValueOnce({ request_ids: ["r1", "r2"] });
    await click(button("Ask for 2 sources")!);
    expect(harness.apiFetch).toHaveBeenLastCalledWith("/connectors/login-requests", {
      method: "POST",
      body: JSON.stringify({
        project_id: "p1",
        recipient_user_id: "u-info",
        connector_ids: ["s1", "s2"],
      }),
    });
    expect(onSent).toHaveBeenCalledWith("Asked Info to sign in for 2 sources.");
    expect(onClose).toHaveBeenCalled();
  });

  it("asks for a single source after unticking the others", async () => {
    harness.apiFetch.mockResolvedValueOnce(teammates);
    const { onSent } = await open();
    await choose("u-sam");
    await click(checkboxes()[1]);
    await click(checkboxes()[2]);
    harness.apiFetch.mockResolvedValueOnce({ request_ids: ["r1"] });
    await click(button("Ask")!);
    expect(JSON.parse(harness.apiFetch.mock.lastCall![1].body)).toMatchObject({
      recipient_user_id: "u-sam",
      connector_ids: ["s1"],
    });
    expect(onSent).toHaveBeenCalledWith(
      "Asked sam@example.com to sign in for Source s1.",
    );
  });

  it("keeps the dialog open with the reason when sending fails", async () => {
    harness.apiFetch.mockResolvedValueOnce(teammates);
    const { onClose, onSent } = await open();
    await choose("u-sam");
    harness.apiFetch.mockRejectedValueOnce(new Error("Not allowed"));
    await click(button("Ask for 3 sources")!);
    expect(dialog().querySelector("[role=alert]")?.textContent).toBe("Not allowed");
    expect(onSent).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    expect(button("Ask for 3 sources")?.disabled).toBe(false);
  });

  it("says why when teammates cannot load", async () => {
    harness.apiFetch.mockRejectedValueOnce(new Error("Server down"));
    await open(undefined, () =>
      expect(dialog().querySelector("[role=alert]")?.textContent).toBe("Server down"),
    );
    expect(dialog().querySelector("select")?.disabled).toBe(true);
    expect(button("Ask for 3 sources")?.disabled).toBe(true);
  });
});
