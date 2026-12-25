import { describe, expect, it } from "vitest";

import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import type { ProjectConnection } from "../useProjectConnections";
import type { ConnectionSyncSchedule, SyncPipeline, SyncStart } from "../useSyncSchedules";
import {
  chosenResources,
  groupByLogin,
  nextSync,
  readScope,
  scheduleLines,
  sharedPlace,
} from "./syncInventory";

function source(overrides: Partial<ProjectConnection> = {}): ProjectConnection {
  return {
    id: "c1",
    account_id: "a1",
    connector_type: "google_drive",
    display_name: "Roster drive",
    status: "active",
    consecutive_failures: 0,
    last_error_kind: null,
    last_sync_at: null,
    config_json: {},
    ...overrides,
  };
}

function account(labels: Record<string, string>): ConnectedAccount {
  return { resource_config: { resource_labels: labels } } as unknown as ConnectedAccount;
}

function start(overrides: Partial<SyncStart> = {}): SyncStart {
  return {
    trigger_type: "interval",
    enabled: true,
    config: { interval_minutes: 60 },
    next_fire_at: null,
    ...overrides,
  };
}

function pipeline(overrides: Partial<SyncPipeline> = {}): SyncPipeline {
  return {
    id: "p1",
    name: "Roster sync",
    triggers_enabled: true,
    starts: [start()],
    ...overrides,
  };
}

const folderUrl = (id: string) => `https://drive.google.com/drive/folders/${id}`;
const fileUrl = (id: string) => `https://drive.google.com/open?id=${id}`;
const names = (scope: { items: { name: string | null }[] }) => scope.items.map((item) => item.name);

describe("readScope", () => {
  it("names the settings that choose what a type with no picker reads", () => {
    const spec = {
      scope_fields: ["entities", "realm"],
      config_schema: {
        type: "object" as const,
        properties: {
          entities: {
            type: "array" as const,
            title: "Entities",
            items: { type: "string" as const, enum: ["Account", "Customer"] },
          },
          realm: { type: "string" as const },
        },
      },
    };
    const scope = readScope(
      source({
        connector_type: "quickbooks",
        config_json: { entities: ["Account", "Customer"], realm: "", max_pages: 5 },
      }),
      undefined,
      spec,
    );
    expect(scope.everything).toBe(false);
    expect(scope.settings.map((setting) => [setting.key, setting.value])).toEqual([
      ["entities", ["Account", "Customer"]],
    ]);
    expect(scope.settings[0].field?.title).toBe("Entities");
  });

  it("reads everything when a type with no picker sets none of its scope settings", () => {
    const scope = readScope(
      source({ connector_type: "quo", config_json: { include_call_details: true } }),
      undefined,
      {
        scope_fields: [],
        config_schema: { type: "object" },
      },
    );
    expect(scope.everything).toBe(true);
    expect(scope.settings).toEqual([]);
  });

  it("reads the one folder an older Drive setup names", () => {
    const scope = readScope(
      source({ config_json: { folder_id: "F1", resource_labels: { F1: "Coach schedules" } } }),
      undefined,
    );
    expect(scope.everything).toBe(false);
    expect(scope.items).toEqual([
      { id: "F1", kind: "folder", name: "Coach schedules", url: folderUrl("F1") },
    ]);
  });

  it("reads a whole shared drive only when nothing in it is named", () => {
    expect(
      readScope(source({ config_json: { drive_id: "D1" } }), undefined).items,
    ).toEqual([{ id: "D1", kind: "folder", name: null, url: folderUrl("D1") }]);
    expect(
      readScope(source({ config_json: { drive_id: "D1", folder_id: "F1" } }), undefined)
        .items,
    ).toEqual([{ id: "F1", kind: "folder", name: null, url: folderUrl("F1") }]);
  });

  it("names chosen folders and files, preferring the source's own labels", () => {
    const scope = readScope(
      source({
        config_json: {
          folder_ids: ["f1"],
          file_ids: ["x1", "x2"],
          resource_labels: { x1: "SITE WORK LOG.xlsx" },
        },
      }),
      account({ f1: "Client roster", x1: "Old name" }),
    );
    expect(scope).toEqual({
      everything: false,
      pickable: true,
      items: [
        { id: "f1", name: "Client roster", kind: "folder", url: folderUrl("f1") },
        { id: "x1", name: "SITE WORK LOG.xlsx", kind: "file", url: fileUrl("x1") },
        { id: "x2", name: null, kind: "file", url: fileUrl("x2") },
      ],
      settings: [],
    });
  });

  it("reads everything the login can see when nothing is chosen", () => {
    expect(readScope(source({ config_json: null }), undefined)).toEqual({
      everything: true,
      pickable: true,
      items: [],
      settings: [],
    });
  });

  it("names Slack channels and Asana projects by their own keys", () => {
    expect(
      names(
        readScope(
          source({ connector_type: "slack", config_json: { channel_ids: ["C1"] } }),
          account({ C1: "#acme-tech" }),
        ),
      ),
    ).toEqual(["#acme-tech"]);
    expect(
      names(
        readScope(
          source({ connector_type: "asana", config_json: { project_ids: "P1" } }),
          account({ P1: "Recruiting board" }),
        ),
      ),
    ).toEqual(["Recruiting board"]);
  });

  it("links each item to where it opens in its provider's app", () => {
    const links = (
      connector_type: string,
      config_json: Record<string, unknown>,
      login?: Record<string, unknown>,
    ) =>
      readScope(
        source({ connector_type, config_json }),
        login && ({ resource_config: login } as unknown as ConnectedAccount),
      ).items.map((item) => item.url);
    expect(links("slack", { workspace_id: "T01", channel_ids: ["C1", "G2", "D3"] })).toEqual([
      "https://app.slack.com/client/T01/C1",
      "https://app.slack.com/client/T01/G2",
      null,
    ]);
    // The workspace may be saved on the login rather than the source.
    expect(links("slack", { channel_ids: ["C1"] }, { workspace_id: "T01" })).toEqual([
      "https://app.slack.com/client/T01/C1",
    ]);
    expect(links("slack", { channel_ids: ["C1"] })).toEqual([null]);
    expect(links("asana", { project_ids: ["1209", "P1"] })).toEqual([
      "https://app.asana.com/0/1209/list",
      null,
    ]);
    const jira = (site_url: string) => links("jira", { site_url, project_keys: ["ACME", "acme"] });
    expect(jira("https://acme.atlassian.net/")).toEqual(["https://acme.atlassian.net/browse/ACME", null]);
    expect(jira("https://example.com")).toEqual([null, null]);
    expect(links("github", { repos: ["lodge-data/site.io", "../x"] })).toEqual([
      "https://github.com/lodge-data/site.io",
      null,
    ]);
    expect(links("airtable", { base_ids: ["appAbc1", "tblAbc"] })).toEqual([
      "https://airtable.com/appAbc1",
      null,
    ]);
    expect(links("google_drive", { folder_ids: ["a/b"] })).toEqual([null]);
    // Gmail labels and calendars have no page of their own to open.
    expect(links("gmail", { label_ids: ["INBOX"] })).toEqual([null]);
    expect(links("google_calendar", { calendar_ids: ["primary"] })).toEqual([null]);
  });

  it("says a source without a picker reads everything it is set up for", () => {
    expect(readScope(source({ connector_type: "postgres" }), undefined)).toEqual({
      everything: true,
      pickable: false,
      items: [],
      settings: [],
    });
  });

  it("reads only the files the server says a narrowed Drive source reads", () => {
    const scope = readScope(
      source({
        config_json: { resource_labels: { s1: "Acme Service Requests" } },
        reads_only_file_ids: ["s1", "s2"],
      }),
      undefined,
    );
    expect(scope).toEqual({
      everything: false,
      pickable: true,
      items: [
        { id: "s1", name: "Acme Service Requests", kind: "file", url: fileUrl("s1") },
        { id: "s2", name: null, kind: "file", url: fileUrl("s2") },
      ],
      settings: [],
    });
  });

  it("names files by what the last sync read, over older saved labels", () => {
    const scope = readScope(
      source({
        config_json: { resource_labels: { s1: "Old roster name" } },
        reads_only_file_ids: ["s1", "s2"],
        last_sync_summary: { chosen_names: { s1: "SITE WORK LOG.xlsx", s2: "Pipeline" } },
      }),
      undefined,
    );
    expect(names(scope)).toEqual(["SITE WORK LOG.xlsx", "Pipeline"]);
  });
});

describe("chosenResources", () => {
  it("keeps chosen folders and files apart for the detail view", () => {
    const chosen = chosenResources(
      source({ config_json: { folder_ids: ["f1"], file_ids: ["x1"] } }),
      account({ f1: "Client roster" }),
    );
    expect(chosen.picker).toBeDefined();
    expect(chosen.items).toEqual(["f1"]);
    expect(chosen.files).toEqual(["x1"]);
    expect(chosen.labels).toEqual({ f1: "Client roster" });
  });

  it("has no picker for a source without one", () => {
    expect(chosenResources(source({ connector_type: "postgres" }), undefined)).toMatchObject({
      picker: undefined,
      items: [],
      files: [],
    });
  });
});

describe("scheduleLines", () => {
  const connectors = new Map([["c1", { display_name: "Roster drive" }]]);

  it("describes each pipeline's active starts in plain words", () => {
    const [line] = scheduleLines(
      [
        pipeline({
          starts: [
            start(),
            start({
              trigger_type: "connector_completion",
              config: { connector_id: "c1" },
            }),
            start({ trigger_type: "cron", enabled: false, config: { schedule: "0 6 * * *" } }),
          ],
        }),
      ],
      connectors,
    );
    expect(line).toEqual({
      pipelineId: "p1",
      pipelineName: "Roster sync",
      starts: ["Every hour", "When Roster drive gets new data"],
      paused: false,
    });
  });

  it("leaves out running by hand when something else starts the pipeline", () => {
    const [line] = scheduleLines(
      [pipeline({ starts: [start(), start({ trigger_type: "manual", config: {} })] })],
      connectors,
    );
    expect(line.starts).toEqual(["Every hour"]);
  });

  it("says a pipeline runs by hand when nothing else starts it", () => {
    const [line] = scheduleLines(
      [pipeline({ starts: [start({ trigger_type: "manual", config: {} })] })],
      connectors,
    );
    expect(line.starts).toHaveLength(1);
    expect(line.starts[0]).not.toBe("");
  });

  it("names the zone a clock-time schedule runs in", () => {
    const [line] = scheduleLines(
      [
        pipeline({
          starts: [
            start({
              trigger_type: "cron",
              config: { schedule: "0 6 * * 1-5", timezone: "America/Chicago" },
            }),
            start({
              trigger_type: "cron",
              config: { schedule: "0 6 * * *", timezone: "Europe/Berlin" },
            }),
          ],
        }),
      ],
      connectors,
    );
    expect(line.starts).toEqual([
      "Every weekday at 6:00 AM · Central (Chicago)",
      "Every day at 6:00 AM · Europe/Berlin",
    ]);
  });

  it("marks a pipeline whose automatic starts are paused", () => {
    const [line] = scheduleLines([pipeline({ triggers_enabled: false })], connectors);
    expect(line.paused).toBe(true);
    expect(line.starts).toEqual(["Every hour"]);
  });

  it("does not call a manual-only pipeline paused", () => {
    const [line] = scheduleLines(
      [
        pipeline({
          triggers_enabled: false,
          starts: [start({ trigger_type: "manual", config: {} })],
        }),
      ],
      connectors,
    );
    expect(line.paused).toBe(false);
  });
});

describe("nextSync", () => {
  it("is never when no pipeline syncs the connection", () => {
    expect(nextSync([])).toEqual({ kind: "never" });
  });

  it("is the earliest next start across running pipelines", () => {
    expect(
      nextSync([
        pipeline({ starts: [start({ next_fire_at: "2026-12-02T10:00:00Z" })] }),
        pipeline({
          id: "p2",
          starts: [
            start({ next_fire_at: "2026-12-01T22:00:00Z" }),
            start({ enabled: false, next_fire_at: "2026-12-01T21:00:00Z" }),
          ],
        }),
        pipeline({
          id: "p3",
          triggers_enabled: false,
          starts: [start({ next_fire_at: "2026-12-01T20:00:00Z" })],
        }),
      ]),
    ).toEqual({ kind: "at", at: "2026-12-01T22:00:00Z" });
  });

  it("waits for new data when a running pipeline follows the connection", () => {
    expect(
      nextSync([
        pipeline({
          starts: [start({ trigger_type: "connector_completion", config: {} })],
        }),
      ]),
    ).toEqual({ kind: "on_new_data" });
  });

  it("follows the schedule when its next time is not worked out yet", () => {
    expect(nextSync([pipeline()])).toEqual({ kind: "scheduled" });
  });

  it("is paused when every automatic start belongs to a paused pipeline", () => {
    expect(nextSync([pipeline({ triggers_enabled: false })])).toEqual({ kind: "paused" });
  });

  it("ignores starts that are turned off", () => {
    expect(nextSync([pipeline({ starts: [start({ enabled: false })] })])).toEqual({
      kind: "manual",
    });
  });

  it("is manual when the only starts are clicks", () => {
    expect(
      nextSync([pipeline({ starts: [start({ trigger_type: "manual", config: {} })] })]),
    ).toEqual({ kind: "manual" });
  });
});

describe("groupByLogin", () => {
  const names: Record<string, string> = { google_drive: "Google Drive", slack: "Slack" };
  const providerName = (type: string) => names[type] ?? type;
  const login = (id: string, display_name: string, connector_type = "google_drive") =>
    ({ id, display_name, connector_type }) as ConnectedAccount;
  const scheduled = (...ids: string[]) =>
    new Map<string, ConnectionSyncSchedule>(
      ids.map((id) => [id, { connector_id: id, pipelines: [pipeline()], tables: [] }]),
    );

  it("puts each connection under its login, by provider then login name, rows by name", () => {
    const groups = groupByLogin(
      [
        source({ id: "c1", account_id: "a2", display_name: "Zeta" }),
        source({ id: "c2", account_id: "a1", display_name: "Beta" }),
        source({ id: "c3", account_id: "a1", display_name: "Alpha" }),
        source({ id: "c4", account_id: "s1", connector_type: "slack", display_name: "Chat" }),
      ],
      {
        accounts: new Map([
          ["a1", login("a1", "ops@acme.com")],
          ["a2", login("a2", "coach@acme.com")],
          ["s1", login("s1", "Acme", "slack")],
        ]),
        schedules: scheduled("c1", "c2", "c3", "c4"),
        canSeePipelines: true,
        providerName,
      },
    );
    expect(groups.map((group) => group.key)).toEqual(["login:a2", "login:a1", "login:s1"]);
    expect(groups[1].synced.map((item) => item.display_name)).toEqual(["Alpha", "Beta"]);
    expect(groups[1].account?.display_name).toBe("ops@acme.com");
  });

  it("sets apart connections no pipeline syncs", () => {
    const [group] = groupByLogin(
      [source({ id: "c1" }), source({ id: "c2", display_name: "Leftover" })],
      {
        accounts: new Map(),
        schedules: scheduled("c1"),
        canSeePipelines: true,
        providerName,
      },
    );
    expect(group.synced.map((item) => item.id)).toEqual(["c1"]);
    expect(group.idle.map((item) => item.id)).toEqual(["c2"]);
    expect(group.account).toBeUndefined();
    expect(group.accountId).toBe("a1");
  });

  it("sets nothing apart when the viewer cannot see pipelines", () => {
    const [group] = groupByLogin([source({ id: "c1" }), source({ id: "c2" })], {
      accounts: new Map(),
      schedules: new Map(),
      canSeePipelines: false,
      providerName,
    });
    expect(group.synced).toHaveLength(2);
    expect(group.idle).toHaveLength(0);
  });

  it("groups connections holding their own key by provider", () => {
    const groups = groupByLogin(
      [
        source({ id: "c1", account_id: null }),
        source({ id: "c2", account_id: null }),
        source({ id: "c3", account_id: null, connector_type: "slack" }),
      ],
      {
        accounts: new Map(),
        schedules: scheduled("c1", "c2", "c3"),
        canSeePipelines: true,
        providerName,
      },
    );
    expect(groups.map((group) => [group.key, group.synced.length])).toEqual([
      ["own:google_drive", 2],
      ["own:slack", 1],
    ]);
  });
});

describe("sharedPlace", () => {
  const at = (...path: string[]) => ({ found: true, name: "x", path });

  it("is the leading path every item shares", () => {
    expect(sharedPlace([at("My Drive", "Clients", "A"), at("My Drive", "Clients")])).toEqual([
      "My Drive",
      "Clients",
    ]);
  });

  it("is nothing for a single item, an item without a lookup, or one no longer found", () => {
    expect(sharedPlace([at("ws")])).toEqual([]);
    expect(sharedPlace([at("ws"), undefined])).toEqual([]);
    expect(sharedPlace([at("ws"), { found: false }])).toEqual([]);
  });

  it("is nothing when the paths differ from the start", () => {
    expect(sharedPlace([at("a"), at("b")])).toEqual([]);
  });
});
