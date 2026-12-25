import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import type { ConnectorWriteField } from "@/api/connectorWriteTypes";

const harness = vi.hoisted(() => ({ connections: { data: null as unknown, error: null } }));
vi.mock("@/modules/connections/useProjectConnections", () => ({
  useProjectConnections: () => harness.connections,
}));

const SLACK_MESSAGE = () =>
  (harness.connections.data as { types: { write_record_types: never[] }[] }).types[0]
    .write_record_types[0];

import { ConnectorWriteFields } from "./ConnectorWriteFields";
import {
  applicableFields,
  fieldText,
  fieldValue,
  templateForOperation,
} from "./connectorWriteFieldsModel";
import { NotificationConnectionPicker } from "@/modules/pipelines/inspectors/NotificationConnectionPicker";
import { notificationConnectionType } from "@/modules/pipelines/inspectors/notificationConnection";

const field = (
  name: string,
  extra: Partial<ConnectorWriteField> = {},
): ConnectorWriteField => ({
  name,
  label: name.charAt(0).toUpperCase() + name.slice(1),
  description: `${name} help`,
  required_for: [],
  kind: "text",
  operations: [],
  ...extra,
});

const SLACK_FIELDS = [
  field("channel", { required_for: ["update"] }),
  field("user", { operations: ["create"] }),
  field("text", { required_for: ["create", "update"] }),
  field("copy", { kind: "list" }),
  field("ts", { required_for: ["update"], operations: ["update"] }),
];

beforeEach(() => {
  harness.connections = {
    data: {
      connections: [
        { id: "s1", connector_type: "slack", display_name: "Acme Slack", status: "active" },
        { id: "s2", connector_type: "slack", display_name: "Paused Slack", status: "paused" },
        { id: "g1", connector_type: "gmail", display_name: "Ops Gmail", status: "active" },
      ],
      accounts: [],
      typeNames: { slack: "Slack", gmail: "Gmail" },
      types: [
        {
          connector_type: "slack",
          display_name: "Slack",
          write_record_types: [
            {
              name: "Message",
              label: "Slack message",
              operations: ["create", "update"],
              output_fields: ["channel", "ts"],
              fields: SLACK_FIELDS,
            },
          ],
        },
      ],
    },
    error: null,
  };
});

describe("record field model", () => {
  it("shows only the fields an operation accepts", () => {
    expect(applicableFields(SLACK_FIELDS, "create").map((item) => item.name)).toEqual([
      "channel",
      "user",
      "text",
      "copy",
    ]);
    expect(applicableFields(SLACK_FIELDS, "update").map((item) => item.name)).toEqual([
      "channel",
      "text",
      "copy",
      "ts",
    ]);
  });

  it("drops fields that no longer apply when the operation changes", () => {
    const template = { user: "{{owner}}", text: "Late", ts: "1.2" };
    expect(templateForOperation(template, SLACK_FIELDS, "update")).toEqual({ text: "Late", ts: "1.2" });
    expect(templateForOperation({ user: "x" }, SLACK_FIELDS, "update")).toBeUndefined();
  });

  it("round-trips lists and name = value pairs without losing typed text", () => {
    expect(fieldValue("list", "{{backup}}\n\n U2 ")).toEqual(["{{backup}}", "U2"]);
    expect(fieldValue("mapping", "Status = Terminated\nAthlete ID = {{id}}\nNotes")).toEqual({
      Status: "Terminated",
      "Athlete ID": "{{id}}",
      Notes: "",
    });
    expect(fieldText("mapping", { Status: "Terminated", Count: 3 })).toBe(
      "Status = Terminated\nCount = 3",
    );
    expect(fieldText("list", ["a", "b"])).toBe("a\nb");
    expect(fieldValue("text", "  ")).toBeUndefined();
    expect(fieldValue("list", "")).toBeUndefined();
  });
});

describe("ConnectorWriteFields", () => {
  const config = {
    connector_type: "slack",
    record_type: "Message",
    operation: "create",
    record_template: { user: "{{owner}}", copy: ["{{backup}}"] },
  };

  it("renders one input per applicable field with current values and input hints", () => {
    const html = renderToStaticMarkup(
      <ConnectorWriteFields
        recordType={SLACK_MESSAGE()}
        config={config}
        setConfig={vi.fn()}
        inputNames={["owner", "backup"]}
      />,
    );
    expect(html).toContain("Slack message fields");
    expect(html).toContain("Inputs: owner, backup.");
    expect(html).toContain("{{input}}");
    expect(html).toContain('aria-label="User"');
    expect(html).toContain('value="{{owner}}"');
    expect(html).toContain("{{backup}}</textarea>");
    expect(html).not.toContain('aria-label="Ts"');
  });

  it("renders nothing for apps whose record is one object input", () => {
    const html = renderToStaticMarkup(
      <ConnectorWriteFields
        recordType={undefined}
        config={{ connector_type: "quickbooks", record_type: "Vendor", operation: "create" }}
        setConfig={vi.fn()}
        inputNames={[]}
      />,
    );
    expect(html).toBe("");
  });
});

describe("NotificationConnectionPicker", () => {
  it("offers the project's active Slack connections for a Slack destination", () => {
    expect(notificationConnectionType({ destination: "slack" })).toBe("slack");
    expect(notificationConnectionType({ destination: "email", provider: "gmail" })).toBe("gmail");
    expect(notificationConnectionType({ destination: "in_app" })).toBeNull();
    const html = renderToStaticMarkup(
      <NotificationConnectionPicker
        projectId="p1"
        value="s1"
        onChange={vi.fn()}
        formValue={{ destination: "slack" }}
      />,
    );
    expect(html).toContain("Acme Slack");
    expect(html).not.toContain("Paused Slack");
    expect(html).not.toContain("Ops Gmail");
  });

  it("is disabled where the destination needs no connection, and says when none exists", () => {
    const unused = renderToStaticMarkup(
      <NotificationConnectionPicker
        projectId="p1"
        value={undefined}
        onChange={vi.fn()}
        formValue={{ destination: "in_app" }}
      />,
    );
    expect(unused).toContain("Not used by this destination");
    expect(unused).toContain("disabled");
    harness.connections = {
      data: { connections: [], accounts: [], typeNames: { slack: "Slack" }, types: [] },
      error: null,
    };
    const missing = renderToStaticMarkup(
      <NotificationConnectionPicker
        projectId="p1"
        value={undefined}
        onChange={vi.fn()}
        formValue={{ destination: "slack" }}
      />,
    );
    expect(missing).toContain("Connect Slack in this project&#x27;s connectors first.");
  });
});
