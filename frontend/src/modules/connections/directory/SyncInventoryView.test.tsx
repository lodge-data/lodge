// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { MemoryRouter } from "react-router-dom";

const harness = vi.hoisted(() => ({
  apiFetch: vi.fn(),
}));
vi.mock("@/api/client", () => ({ apiFetch: harness.apiFetch }));
vi.mock("@/modules/admin/connectors/ConnectorLogo", () => ({
  ConnectorLogo: () => null,
}));

import { click, mount } from "@/components/ui/__tests__/mount";
import type { ConnectorTypeSpec } from "@/api/types";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import type { ProjectConnection, ProjectConnectionsData } from "../useProjectConnections";
import type { ProjectSyncSchedules } from "../useSyncSchedules";
import { SyncInventoryView } from "./SyncInventoryView";

function source(overrides: Partial<ProjectConnection> = {}): ProjectConnection {
  return {
    id: "c1",
    account_id: null,
    connector_type: "google_drive",
    display_name: "Roster drive",
    status: "active",
    consecutive_failures: 0,
    last_error_kind: null,
    last_sync_at: "2026-12-01T20:00:00Z",
    config_json: {
      file_ids: ["x1"],
      resource_labels: { x1: "SITE WORK LOG.xlsx" },
    },
    ...overrides,
  };
}

function login(overrides: Partial<ConnectedAccount> = {}): ConnectedAccount {
  return {
    id: "a1",
    display_name: "ops@acme.com",
    connector_type: "google_drive",
    status: "active",
    is_owner: false,
    owner_name: "Jordan",
    resource_config: {},
    audience: "tenant",
    project_ids: [],
    allowed_actions: ["read"],
    background_enabled: true,
    ...overrides,
  };
}

const QUICKBOOKS = {
  connector_type: "quickbooks",
  scope_fields: ["entities"],
  config_schema: {
    type: "object",
    properties: {
      entities: { type: "array", title: "Entities", items: { type: "string" } },
      max_pages: { type: "integer", title: "Max pages" },
    },
  },
} as unknown as ConnectorTypeSpec;

function data(
  connections: ProjectConnection[],
  accounts: ConnectedAccount[] = [],
): ProjectConnectionsData {
  return {
    connections,
    accounts,
    shareHints: [],
    typeNames: { google_drive: "Google Drive", slack: "Slack", quickbooks: "QuickBooks Online" },
    types: [QUICKBOOKS],
    supportedActions: {},
    policy: {} as ProjectConnectionsData["policy"],
    canShareTenant: false,
  };
}

const SCHEDULES: ProjectSyncSchedules = {
  can_see_pipelines: true,
  connections: [
    {
      connector_id: "c1",
      pipelines: [
        {
          id: "p1",
          name: "Acme Service Requests",
          triggers_enabled: true,
          starts: [
            {
              trigger_type: "interval",
              enabled: true,
              config: { interval_minutes: 60 },
              next_fire_at: "2099-01-01T00:00:00Z",
            },
          ],
        },
      ],
      tables: [
        {
          id: "t1",
          name: "SITE WORK LOG - West-26 Rooms",
          row_count: 1204,
          updated_at: "2026-12-01T20:00:00Z",
        },
      ],
    },
    { connector_id: "c2", pipelines: [], tables: [] },
  ],
};

const ROWS = "li[aria-label] li.grid > button .font-medium";

async function view(
  connections = [source(), source({ id: "c2", connector_type: "slack", display_name: "Team chat", config_json: {} })],
  {
    onOpenSource = vi.fn(),
    onOpenAccount = vi.fn(),
    accounts = [] as ConnectedAccount[],
  } = {},
) {
  const mounted = await mount(
    <MemoryRouter>
      <SyncInventoryView
        data={data(connections, accounts)}
        projectId="proj"
        projectNames={new Map()}
        syncs={{}}
        onOpenSource={onOpenSource}
        onOpenAccount={onOpenAccount}
      />
    </MemoryRouter>,
  );
  await act(async () => {});
  return mounted.host;
}

describe("SyncInventoryView", () => {
  beforeEach(() => harness.apiFetch.mockReset());

  it("reads the whole project's schedules in one request", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    await view();
    expect(harness.apiFetch).toHaveBeenCalledTimes(1);
    expect(harness.apiFetch.mock.calls[0][0]).toBe("/connectors/sync-schedules?project_id=proj");
  });

  it("shows what each source reads, how it syncs and the tables it brought in", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const host = await view();
    const rows = [...host.querySelectorAll("li")].filter((row) =>
      row.textContent?.includes("Google Drive"),
    );
    const roster = rows[0];
    expect(roster.textContent).toContain("SITE WORK LOG.xlsx");
    expect(roster.textContent).toContain("Every hour");
    expect(roster.textContent).toContain("Pipeline: Acme Service Requests");
    expect(roster.textContent).toContain("1 table brought in");
    const [file, table] = roster.querySelectorAll("a");
    expect(file.textContent).toBe("SITE WORK LOG.xlsx");
    expect(table.textContent).toBe("SITE WORK LOG - West-26 Rooms");
    expect(table.getAttribute("href")).toContain("t1");
    expect(roster.textContent).toContain("1,204 rows");
  });

  it("opens each item it reads in the provider's own app, in a new tab", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const host = await view();
    const file = [...host.querySelectorAll("a")].find(
      (link) => link.textContent === "SITE WORK LOG.xlsx",
    )!;
    expect(file.getAttribute("href")).toBe("https://drive.google.com/open?id=x1");
    expect(file.getAttribute("target")).toBe("_blank");
    expect(file.getAttribute("rel")).toBe("noreferrer");
  });

  it("links a OneDrive folder through the lookup, since its id alone has no address", async () => {
    harness.apiFetch.mockImplementation(async (path?: string) =>
      String(path).startsWith("/connectors/accounts/")
        ? { paths: { f1: { found: true, name: "Coaches", url: "https://onedrive.live.com/f1" } } }
        : SCHEDULES,
    );
    const host = await view([
      source({
        account_id: "a1",
        connector_type: "onedrive",
        config_json: { folder_id: "f1", resource_labels: { f1: "Coaches" } },
      }),
    ]);
    await act(async () => {});
    const folder = [...host.querySelectorAll("a")].find((link) => link.textContent === "Coaches");
    expect(folder?.getAttribute("href")).toBe("https://onedrive.live.com/f1");
  });

  it("does not repeat the login's logo and name on its rows", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const host = await view([source({ account_id: "a1", display_name: "Google Drive" })], {
      accounts: [login()],
    });
    const drive = host.querySelector('li[aria-label="Google Drive"]')!;
    const row = drive.querySelector(":scope > ul > li")!;
    const button = row.querySelector("button")!;
    expect(button.textContent).toBe("Connection settings");
    expect(button.getAttribute("aria-label")).toBe("Google Drive connection settings");
    // The login header above carries the provider's logo; the row does not.
    expect(button.querySelector("svg, img")).toBeNull();
  });

  it("names a row by its connection when that says more than its login", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const host = await view([source({ account_id: "a1" })], { accounts: [login()] });
    const row = host.querySelector('li[aria-label="Google Drive"] > ul > li')!;
    const button = row.querySelector("button")!;
    expect(button.textContent).toBe("Roster drive");
    expect(button.getAttribute("aria-label")).toBeNull();
    expect(button.querySelector("svg, img")).toBeNull();
  });

  it("says up top how many connections bring data in and how many are idle", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const host = await view();
    expect(host.querySelector("p")?.textContent).toBe(
      "1 connection brings data into this project. 1 more is connected, but nothing syncs it.",
    );
  });

  it("keeps logins nothing syncs out of the table, in one section below it", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const host = await view();
    const names = [...host.querySelectorAll(ROWS)].map((node) => node.textContent);
    expect(names).toEqual(["Roster drive"]);
    const below = host.querySelector<HTMLDetailsElement>(":scope > div > details")!;
    expect(below.open).toBe(true);
    expect(below.querySelector("summary")?.textContent).toContain(
      "1 login connected, nothing syncs from it",
    );
    const slack = below.querySelector('li[aria-label="Slack"]')!;
    expect(slack.textContent).toContain("Team chat");
    expect(host.querySelector('li[aria-label="Google Drive"] > details')).toBeNull();
  });

  it("lists no connection under an idle login when it only repeats the login's name", async () => {
    harness.apiFetch.mockResolvedValue({
      can_see_pipelines: true,
      connections: [{ connector_id: "c1", pipelines: [], tables: [] }],
    });
    const host = await view([source({ account_id: "a1", display_name: "Google Drive" })], {
      accounts: [login()],
    });
    const below = host.querySelector(":scope > div > details")!;
    const drive = below.querySelector('li[aria-label="Google Drive"]')!;
    expect(drive.querySelector("button")?.textContent).toBe("Google Drive · ops@acme.com");
    expect(drive.querySelector(":scope > ul")).toBeNull();
  });

  it("says when nothing syncs at all", async () => {
    harness.apiFetch.mockResolvedValue({
      can_see_pipelines: true,
      connections: [{ connector_id: "c1", pipelines: [], tables: [] }],
    });
    const host = await view([source()]);
    expect(host.textContent).toContain("Nothing syncs into this project yet.");
    expect(host.querySelector(ROWS)).toBeNull();
  });

  it("groups connections under the login they sign in with", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const host = await view(
      [
        source({ id: "c1", account_id: "a1", display_name: "Roster drive" }),
        source({ id: "c3", account_id: "a1", display_name: "Access sheet" }),
        source({ id: "c2", account_id: "a2", connector_type: "slack", display_name: "Team chat", config_json: {} }),
      ],
      {
        accounts: [
          login({ provider_login: "ops@acme.com" }),
          login({ id: "a2", connector_type: "slack", display_name: "Slack", is_owner: true, audience: "personal" }),
        ],
      },
    );
    const groups = [...host.querySelectorAll("li[aria-label]")];
    expect(groups.map((group) => group.getAttribute("aria-label"))).toEqual(["Google Drive", "Slack"]);
    const drive = groups[0];
    expect(drive.querySelector("button")?.textContent).toBe("Google Drive · ops@acme.com");
    // The Google account the login signs in as leads; the person who connected it follows.
    expect(drive.textContent).toContain("Google Drive account: ops@acme.com");
    expect(drive.textContent).toContain("Lodge owner: Jordan");
    expect(drive.textContent).toContain("Everyone in your organization");
    const synced = [...drive.querySelectorAll(":scope > ul li.grid > button .font-medium")];
    expect(synced.map((node) => node.textContent)).toEqual(["Roster drive"]);
    const idle = drive.querySelector(":scope > details")!;
    expect(idle.querySelector("summary")?.textContent).toContain(
      "1 more connection on this login, nothing syncs it",
    );
    expect(
      [...idle.querySelectorAll("li > button span.block.font-medium")].map((node) => node.textContent),
    ).toEqual(["Access sheet"]);
    const slack = groups[1];
    expect(slack.querySelector("button")?.textContent).toBe("Slack");
    // Lodge has not learned the Slack account yet, so it names only who connected it.
    expect(slack.textContent).toContain("Lodge owner: you");
    expect(slack.textContent).not.toContain("Slack account:");
  });

  it("opens the login when its header is clicked", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const onOpenAccount = vi.fn();
    const host = await view([source({ account_id: "a1" })], { accounts: [login()], onOpenAccount });
    await click(host.querySelector("li[aria-label] > div button")!);
    expect(onOpenAccount).toHaveBeenCalledWith("a1");
  });

  it("flags a login whose access was revoked", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const host = await view([source({ account_id: "a1" })], {
      accounts: [login({ status: "revoked" })],
    });
    expect(host.querySelector("li[aria-label] > div")?.textContent).toContain("Access revoked");
  });

  it("names a login the viewer cannot open without a link to it", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const host = await view([source({ account_id: "hidden" })]);
    const header = host.querySelector("li[aria-label] > div")!;
    expect(header.querySelector("button")).toBeNull();
    expect(header.textContent).toContain("Lodge owner: a teammate");
  });

  it("groups connections holding their own key by provider", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const host = await view();
    const header = host.querySelector('li[aria-label="Google Drive"] > div')!;
    expect(header.querySelector("button")).toBeNull();
    expect(header.textContent).toContain("Each connection holds its own sign-in");
  });

  it("names the settings that choose what a source with no picker reads", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const host = await view([
      source({
        connector_type: "quickbooks",
        display_name: "Books",
        config_json: { entities: ["Account", "Customer", "Payment"], max_pages: 5 },
      }),
    ]);
    const row = host.querySelector("li[aria-label] li")!;
    expect(row.textContent).toContain("Entities: Account, Customer, Payment");
    expect(row.textContent).not.toContain("Max pages");
    expect(row.textContent).not.toContain("Everything");
  });

  it("says schedules are hidden when the viewer cannot see pipelines", async () => {
    harness.apiFetch.mockResolvedValue({
      can_see_pipelines: false,
      connections: SCHEDULES.connections.map((item) => ({ ...item, pipelines: [] })),
    });
    const host = await view();
    expect(host.textContent).toContain("schedules are hidden");
    expect(host.textContent).not.toContain("Nothing syncs it");
  });

  it("says nothing is connected without asking for schedules", async () => {
    const host = await view([]);
    expect(host.textContent).toContain("Nothing is connected to this project yet.");
    expect(harness.apiFetch).not.toHaveBeenCalled();
  });

  it("names files a narrowed source reads, looking up only that source", async () => {
    harness.apiFetch.mockImplementation(async (path?: string) =>
      String(path).startsWith("/connectors/accounts/")
        ? { paths: { s2: { found: true, name: "Acme Service Requests", path: ["My Drive"] } } }
        : SCHEDULES,
    );
    const sheets = source({
      account_id: "a1",
      config_json: { resource_labels: { s1: "SITE WORK LOG.xlsx" } },
      reads_only_file_ids: ["s1", "s2"],
    });
    const host = await view([sheets]);
    await act(async () => {});
    const row = host.querySelector("li[aria-label] li")!;
    expect(row.textContent).toContain("SITE WORK LOG.xlsx");
    expect(row.textContent).toContain("Acme Service Requests");
    expect(row.textContent).not.toContain("Everything this");
    const lookups = harness.apiFetch.mock.calls
      .map((call) => call[0] as string)
      .filter((path) => path.startsWith("/connectors/accounts/"));
    expect(lookups).toEqual(["/connectors/accounts/a1/paths?project_id=proj&connector_id=c1"]);
  });

  it("says once where every item lives and counts the ones it could not name", async () => {
    harness.apiFetch.mockImplementation(async (path?: string) =>
      String(path).startsWith("/connectors/accounts/")
        ? {
            paths: {
              p1: { found: true, name: "Sponsor Board", path: ["acme.example"] },
              p2: { found: true, name: "Volunteer Pipeline", path: ["acme.example"] },
            },
          }
        : SCHEDULES,
    );
    const host = await view([
      source({
        account_id: "a1",
        connector_type: "slack",
        config_json: { channel_ids: ["p1", "p2", "n1", "n2", "n3"] },
      }),
    ]);
    await act(async () => {});
    const row = host.querySelector("li[aria-label] li")!;
    expect(row.textContent).toContain("In acme.example");
    expect(row.textContent?.match(/acme\.example/g)).toHaveLength(1);
    expect(row.textContent).toContain("Sponsor Board");
    expect(row.textContent).toContain("3 channels Lodge couldn't name");
    expect(row.textContent).not.toContain("Name unavailable");
  });

  it("shows the first items and the rest on request", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const labels = Object.fromEntries(
      Array.from({ length: 11 }, (_, index) => [`f${index}`, `Sheet ${index}`]),
    );
    const host = await view([
      source({ config_json: { file_ids: Object.keys(labels), resource_labels: labels } }),
    ]);
    const row = host.querySelector("li[aria-label] li")!;
    expect(row.textContent).toContain("Sheet 7");
    expect(row.textContent).not.toContain("Sheet 8");
    const more = row.querySelector("button[aria-expanded]")!;
    expect(more.textContent).toBe("+3 more");
    await click(more);
    expect(row.textContent).toContain("Sheet 10");
    expect(more.textContent).toBe("Show fewer");
  });

  it("does not look anything up when every chosen item has a name", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const host = await view([
      source({
        account_id: "a1",
        config_json: {},
        reads_only_file_ids: ["s1"],
        last_sync_summary: { chosen_names: { s1: "Acme Service Requests" } },
      }),
    ]);
    expect(host.textContent).toContain("Acme Service Requests");
    expect(
      harness.apiFetch.mock.calls.some((call) => String(call[0]).startsWith("/connectors/accounts/")),
    ).toBe(false);
  });

  it("opens the source when its name is clicked", async () => {
    harness.apiFetch.mockResolvedValue(SCHEDULES);
    const onOpen = vi.fn();
    const host = await view(undefined, { onOpenSource: onOpen });
    await click(host.querySelector("li[aria-label] li > button")!);
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ id: "c1" }));
  });

  it("shows a failed load with a retry that asks again", async () => {
    harness.apiFetch.mockRejectedValueOnce(new Error("Server unavailable"));
    harness.apiFetch.mockResolvedValueOnce(SCHEDULES);
    const host = await view();
    expect(host.querySelector('[role="alert"]')?.textContent).toContain("Server unavailable");
    await click(host.querySelector('[role="alert"] button')!);
    await act(async () => {});
    expect(harness.apiFetch).toHaveBeenCalledTimes(2);
    expect(host.textContent).toContain("Roster drive");
  });
});
