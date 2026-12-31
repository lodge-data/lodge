// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";

import { click, mount } from "@/components/ui/__tests__/mount";
import { AccountDetailView } from "./AccountDetailView";
import { loginProblem } from "./loginProblem";
import { sourceNeedsAttention, sourceStatus } from "./sourceStatus";
import { signInAgainUrl } from "../signInAgain";

const goToSignIn = vi.hoisted(() => vi.fn());
vi.mock("../signInAgain", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../signInAgain")>()),
  goToSignIn,
}));
vi.mock("@/providers/ConfirmProvider", () => ({ useConfirm: () => vi.fn() }));
vi.mock("./LoginReach", () => ({ LoginReach: () => null }));
vi.mock("@/modules/admin/connectors/ConnectorLogo", () => ({
  ConnectorLogo: () => null,
}));

type Props = ComponentProps<typeof AccountDetailView>;

afterEach(() => goToSignIn.mockReset());

function source(id: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    account_id: "a1",
    connector_type: "google_drive",
    display_name: id,
    status: "active",
    consecutive_failures: 0,
    last_error_kind: null,
    last_sync_at: null,
    ...extra,
  };
}

async function render({
  owner = true,
  status = "active",
  connections = [source("Roster")],
}: {
  owner?: boolean;
  status?: string;
  connections?: ReturnType<typeof source>[];
} = {}) {
  const noop = vi.fn();
  const onBringIn = vi.fn();
  const { host } = await mount(
    <AccountDetailView
      account={
        {
          id: "a1",
          connector_type: "google_drive",
          display_name: "Google Drive",
          owner_name: "Sam",
          is_owner: owner,
          status,
          resource_config: {},
          audience: "projects",
          project_ids: ["proj"],
          background_enabled: true,
          allowed_actions: ["read"],
        } as Props["account"]
      }
      spec={
        {
          connector_type: "google_drive",
          display_name: "Google Drive",
          supports_oauth: true,
          config_schema: { properties: {} },
        } as unknown as Props["spec"]
      }
      data={
        {
          connections,
          policy: { allow_writes: true, allow_background: true },
          supportedActions: { google_drive: ["read"] },
        } as unknown as Props["data"]
      }
      projectId="proj"
      projects={[{ id: "proj", name: "Project" }]}
      projectNames={new Map([["proj", "Project"]])}
      syncs={{}}
      onBack={noop}
      onChanged={noop}
      onBringIn={onBringIn}
      onOpenSource={noop}
    />,
  );
  return { host, onBringIn };
}

function signInButton(host: HTMLElement) {
  return [...host.querySelectorAll("button")].find((button) =>
    button.textContent?.includes("Sign in again"),
  );
}

it("fixes a revoked login in one click, in place, without the new-connection setup", async () => {
  const { host, onBringIn } = await render({ status: "revoked" });
  const banner = host.querySelector("[role=alert]");
  expect(banner?.textContent).toContain("Google Drive stopped accepting this login");
  const button = banner?.querySelector("button");
  expect(button?.textContent).toContain("Sign in again");

  await click(button!);

  expect(onBringIn).not.toHaveBeenCalled();
  expect(goToSignIn).toHaveBeenCalledTimes(1);
  const url = new URL(goToSignIn.mock.calls[0][0], "https://lodge.test");
  expect(url.pathname).toBe("/api/connectors/oauth/google_drive/authorize");
  expect(url.searchParams.get("account_id")).toBe("a1");
  expect(url.searchParams.get("project_id")).toBe("proj");
  const next = new URL(url.searchParams.get("next")!, "https://lodge.test");
  expect(next.pathname).toBe("/projects/proj/connections");
  expect(next.searchParams.get("connection_account")).toBe("a1");
});

it("puts the fix in the banner when the login can't see what its connections read", async () => {
  const { host } = await render({
    connections: [
      source("Roster", {
        last_sync_summary: {
          warnings: [
            { code: "configured_item_unreadable", message: "Skipped file A." },
            { code: "configured_item_unreadable", message: "Skipped file B." },
          ],
        },
      }),
    ],
  });
  const banner = host.querySelector("[role=alert]");
  expect(banner?.textContent).toContain("can't see 2 items");
  expect(banner?.querySelector("button")?.textContent).toContain("Sign in again");
});

it("offers sign in again in the header when nothing is wrong", async () => {
  const { host } = await render();
  expect(host.querySelector("[role=alert]")).toBeNull();
  expect(signInButton(host)).toBeDefined();
});

it("asks the owner instead when the viewer doesn't own the login", async () => {
  const { host } = await render({ owner: false, status: "revoked" });
  expect(host.querySelector("[role=alert]")?.textContent).toContain(
    "Ask Sam to sign in again.",
  );
  expect(signInButton(host)).toBeUndefined();
});

it("keeps the page's other parameters on the return path", () => {
  const url = new URL(
    signInAgainUrl({
      connectorType: "asana",
      accountId: "a9",
      projectId: "p",
      returnTo: "/projects/p/connections?connection=c1",
    }),
    "https://lodge.test",
  );
  expect(url.pathname).toBe("/api/connectors/oauth/asana/authorize");
  expect(url.searchParams.get("next")).toBe("/projects/p/connections?connection=c1");
});

it("reads a stopped connection as a sign-in problem", () => {
  expect(
    loginProblem({ status: "active" }, "Asana", [
      source("Tasks", { status: "error", last_error_kind: "auth_revoked" }) as never,
    ]),
  ).toContain("1 connection on this login stopped because Asana refused it.");
  expect(
    loginProblem({ status: "active" }, "Asana", [
      source("Tasks", { status: "error", last_error_kind: "rate_limited" }) as never,
    ]),
  ).toBeNull();
});

it("never calls a connection working while its login can't see some of its items", () => {
  const unreadable = {
    warnings: ["Recruits", "Visits"].map((name) => ({
      code: "configured_item_unreadable",
      message: `Lodge can't open ${name}.`,
    })),
  };
  const connection = source("Sheets", { last_sync_summary: unreadable }) as never;

  expect(sourceStatus(connection)).toEqual({ label: "Can't see 2 items", tone: "warn" });
  expect(sourceNeedsAttention(connection)).toBe(true);
  expect(sourceStatus(source("Sheets") as never).label).toBe("Working");
});
