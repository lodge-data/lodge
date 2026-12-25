// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";

import { click, mount } from "@/components/ui/__tests__/mount";
import { AccountDetailView } from "./AccountDetailView";

vi.mock("@/providers/ConfirmProvider", () => ({ useConfirm: () => vi.fn() }));
vi.mock("./LoginReach", () => ({ LoginReach: () => null }));
vi.mock("@/modules/admin/connectors/ConnectorLogo", () => ({
  ConnectorLogo: () => null,
}));

type Props = ComponentProps<typeof AccountDetailView>;

async function render(owner = true, writes = true, enabled = false) {
  const update = "google_drive.Row.update";
  const account = {
    id: "a1",
    connector_type: "google_drive",
    display_name: "Drive",
    owner_name: "Owner",
    is_owner: owner,
    status: "active",
    resource_config: {},
    audience: "projects",
    project_ids: ["proj"],
    background_enabled: true,
    allowed_actions: enabled ? ["read", update] : ["read"],
  } as Props["account"];
  const data = {
    connections: [],
    policy: { allow_writes: writes, allow_background: true },
    supportedActions: {
      google_drive: [
        "read",
        update,
        "google_drive.Row.create",
        "google_drive.Row.move",
      ],
    },
  } as unknown as Props["data"];
  const spec = {
    connector_type: "google_drive",
    display_name: "Google Drive",
  } as Props["spec"];
  const noop = vi.fn();
  const { host } = await mount(
    <AccountDetailView
      account={account}
      spec={spec}
      data={data}
      projectId="proj"
      projects={[{ id: "proj", name: "Project" }]}
      projectNames={new Map([["proj", "Project"]])}
      syncs={{}}
      onBack={noop}
      onChanged={noop}
      onBringIn={noop}
      onOpenSource={noop}
    />,
  );
  const [updateBox, createBox, moveBox] =
    host.querySelectorAll<HTMLInputElement>("li input[type=checkbox]");
  return { host, updateBox, createBox, moveBox };
}

afterEach(() => window.history.replaceState(null, "", "/"));

it("offers the owner a reconnect for row edits alone", async () => {
  const { host, updateBox, createBox, moveBox } = await render();
  expect(updateBox.disabled).toBe(false);
  expect(createBox.disabled).toBe(true);
  expect(moveBox.disabled).toBe(true);
  await click(updateBox);
  expect(host.textContent).toContain("Save and reconnect Google Drive");
  await click(updateBox);
  expect(host.textContent).not.toContain("Save and reconnect");
});

it.each([
  [false, true],
  [true, false],
])("respects ownership and policy", async (owner, writes) => {
  expect((await render(owner, writes)).updateBox.disabled).toBe(true);
});

it("saves normally when turning off row edits", async () => {
  const { host, updateBox } = await render(true, true, true);
  await click(updateBox);
  expect(host.textContent).toContain("Save changes");
  expect(host.textContent).not.toContain("Save and reconnect");
});

it("explains a canceled Google sign-in on the original login", async () => {
  window.history.replaceState(
    null,
    "",
    "/?connection_account=a1&sheets_consent=declined",
  );
  const { host, updateBox } = await render();
  expect(host.textContent).toContain("Row editing is still off");
  expect(updateBox.checked).toBe(false);
});

async function renderDirectory() {
  const update = "google_directory.User.update";
  const account = {
    id: "d1",
    connector_type: "google_directory",
    display_name: "Directory",
    owner_name: "Admin",
    is_owner: true,
    status: "active",
    resource_config: {},
    audience: "projects",
    project_ids: ["proj"],
    background_enabled: true,
    allowed_actions: ["read"],
  } as Props["account"];
  const data = {
    connections: [],
    policy: { allow_writes: true, allow_background: true },
    supportedActions: {
      google_directory: ["read", "google_directory.Alias.create", update],
    },
  } as unknown as Props["data"];
  const spec = {
    connector_type: "google_directory",
    display_name: "Google Workspace directory",
  } as Props["spec"];
  const noop = vi.fn();
  return mount(
    <AccountDetailView
      account={account}
      spec={spec}
      data={data}
      projectId="proj"
      projects={[{ id: "proj", name: "Project" }]}
      projectNames={new Map([["proj", "Project"]])}
      syncs={{}}
      requestedAction={update}
      onBack={noop}
      onChanged={noop}
      onBringIn={noop}
      onOpenSource={noop}
    />,
  );
}

it("pre-ticks staff editing from the review and reconnects the directory login", async () => {
  const { host } = await renderDirectory();
  expect(host.textContent).toContain(
    "Save and reconnect Google Workspace directory",
  );
  expect(host.textContent).toContain(
    "Sign in with the same Google Workspace administrator",
  );
});

it("explains a canceled directory sign-in on the original login", async () => {
  window.history.replaceState(
    null,
    "",
    "/?connection_account=d1&directory_consent=declined",
  );
  const { host } = await renderDirectory();
  expect(host.textContent).toContain("Staff editing is still off");
});
