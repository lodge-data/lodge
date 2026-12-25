import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import type { ConnectorTypeSpec } from "@/api/types";
import type { ItemPath } from "@/modules/admin/connectors/connectorSetup/useLoginPaths";

const lookup = vi.hoisted(() => ({
  paths: {} as Record<string, ItemPath>,
  loading: false,
  error: null as string | null,
}));
vi.mock("@/modules/admin/connectors/connectorSetup/useLoginPaths", () => ({
  useLoginPaths: () => ({
    paths: lookup.paths,
    loading: lookup.loading,
    error: lookup.error,
  }),
}));

import { LoginReach } from "./LoginReach";

const drive = {
  connector_type: "google_drive",
  display_name: "Google Drive",
} as ConnectorTypeSpec;
const github = {
  connector_type: "github",
  display_name: "GitHub",
  config_schema: {
    type: "object",
    properties: {
      include_closed: { type: "boolean", title: "Include closed issues" },
    },
  },
} as unknown as ConnectorTypeSpec;
const postgres = {
  connector_type: "postgres",
  display_name: "PostgreSQL",
  config_schema: {
    type: "object",
    properties: { schema: { type: "string", title: "Schema" } },
  },
} as unknown as ConnectorTypeSpec;

const ROSTER_ID = "1FakeSheetForTests_00000000000000000000000C";

const render = (
  spec: ConnectorTypeSpec,
  resourceConfig: Record<string, unknown>,
) =>
  renderToStaticMarkup(
    <LoginReach
      provider={spec.display_name}
      spec={spec}
      resourceConfig={resourceConfig}
      accountId="a1"
      projectId="p1"
    />,
  );

beforeEach(() => {
  lookup.paths = {};
  lookup.loading = false;
  lookup.error = null;
});

describe("LoginReach", () => {
  it("shows a login that brings in one spreadsheet by where it lives, never as settings or ids", () => {
    lookup.paths = {
      [ROSTER_ID]: {
        found: true,
        name: "SITE WORK LOG",
        kind: "file",
        path: ["My Drive", "Clients"],
        url: "https://docs.google.com/spreadsheets/d/x",
      },
    };
    const html = render(drive, {
      ingest: {
        audio: "off",
        other: "off",
        video: "off",
        images: "off",
        documents: "off",
        spreadsheets: "off",
      },
      ingest_overrides: {
        sources: { [ROSTER_ID]: { spreadsheets: "tables" } },
      },
    });
    expect(html).toContain(
      "Brings in only 1 item below. Everything else in Google Drive is skipped.",
    );
    expect(html).toContain("My Drive");
    expect(html).toContain("Clients");
    expect(html).toContain("SITE WORK LOG");
    expect(html).toContain("Spreadsheets come in as tables");
    expect(html).not.toContain(ROSTER_ID);
    expect(html).not.toContain("{");
    expect(html).not.toContain("reach everything");
  });

  it("names each chosen folder and file with its path", () => {
    lookup.paths = {
      F1: { found: true, name: "Clients", kind: "folder", path: ["My Drive"] },
      S1: {
        found: true,
        name: "Roster",
        kind: "file",
        path: ["Shared with me"],
      },
    };
    const html = render(drive, { folder_ids: ["F1"], file_ids: ["S1"] });
    expect(html).toContain("Limited to 1 folder and 1 file");
    expect(html).toContain("Shared with me");
    expect(html).toContain("Roster");
    expect(html).not.toContain(">F1<");
    expect(html).not.toContain(">S1<");
  });

  it("never falls back to an id while looking up or when no name was saved", () => {
    lookup.loading = true;
    expect(render(drive, { folder_ids: ["F1"] })).toContain("Looking up…");
    lookup.loading = false;
    const html = render(drive, { folder_ids: ["F1"] });
    expect(html).toContain("Name unavailable");
    expect(html).not.toContain(">F1<");
  });

  it("says so when the login can no longer see an item", () => {
    lookup.paths = { F1: { found: false } };
    const html = render(drive, {
      folder_ids: ["F1"],
      resource_labels: { F1: "Old" },
    });
    expect(html).toContain("Old");
    expect(html).toContain("1 folder unavailable to this login.");
  });

  it("summarizes unavailable Slack channels once and keeps resolved names visible", () => {
    const channelIds = Array.from({ length: 23 }, (_, i) => `C${i}`);
    const slack = {
      connector_type: "slack",
      display_name: "Slack",
    } as ConnectorTypeSpec;
    lookup.paths = Object.fromEntries(
      channelIds.map((id) => [id, { found: false }]),
    );
    lookup.paths.C0 = { found: true, name: "#operations" };
    const html = render(slack, { channel_ids: channelIds });

    expect(html).toContain("Limited to 23 channels");
    expect(html).toContain("#operations");
    expect(html.match(/22 channels unavailable/g)).toHaveLength(1);
    expect(html).not.toContain("An item this login can no longer see");

    lookup.paths = {};
    lookup.error = "Could not look up these items";
    const failed = render(slack, { channel_ids: channelIds });
    expect(failed).toContain("Couldn’t verify the selected items");
    expect(failed).not.toContain("unavailable to this login");
  });

  it("links each chosen channel to where it opens in Slack", () => {
    const slack = { connector_type: "slack", display_name: "Slack" } as ConnectorTypeSpec;
    lookup.paths = { C1: { found: true, name: "#operations" } };
    const html = render(slack, { workspace_id: "T01", channel_ids: ["C1"] });
    expect(html).toContain('href="https://app.slack.com/client/T01/C1"');
  });

  it("links a whole shared drive", () => {
    lookup.paths = { D1: { found: true, name: "Operations", kind: "drive", path: [] } };
    expect(render(drive, { drive_id: "D1" })).toContain(
      'href="https://drive.google.com/drive/folders/D1"',
    );
  });

  it("counts a legacy single folder", () => {
    expect(
      render(drive, { folder_id: "F9", resource_labels: { F9: "Old" } }),
    ).toContain("Limited to 1 folder");
  });

  it("describes a whole shared drive", () => {
    lookup.paths = {
      D1: { found: true, name: "Operations", kind: "drive", path: [] },
    };
    const html = render(drive, { drive_id: "D1" });
    expect(html).toContain("Limited to one shared drive");
    expect(html).toContain("Operations");
  });

  it("says everything when the owner chose nothing", () => {
    expect(render(drive, {})).toContain(
      "Lodge can reach everything this Google Drive login can see.",
    );
  });

  it("describes file types in words, listing what is skipped", () => {
    const html = render(drive, { ingest: { images: "off", video: "off" } });
    expect(html).toContain("Documents come in as searchable text");
    expect(html).toContain("Skipped: Images, Video");
  });

  it("keeps false as a real limit and shows it in words", () => {
    const html = render(github, {
      repos: ["lodge/app"],
      include_closed: false,
    });
    expect(html).toContain("Limited to 1 repository");
    expect(html).toContain("Include closed issues");
    expect(html).toContain("No");
  });

  it("writes nested settings as lines, never JSON", () => {
    const html = render(postgres, {
      schema: "public",
      options: { sslmode: "require" },
    });
    expect(html).toContain("Schema");
    expect(html).toContain("public");
    expect(html).toContain("Options");
    expect(html).toContain("Sslmode: ");
    expect(html).not.toContain("{");
  });

  it("says everything when nothing is limited", () => {
    expect(render(postgres, { schema: "" })).toContain(
      "Lodge can reach everything this PostgreSQL login can see.",
    );
  });
});
