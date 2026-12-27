import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { ConnectorTypeSpec } from "@/api/types";
import { ConnectionReview } from "./ConnectionReview";
import { connectionActionLabel, connectorSetupStages } from "./helpers";

const spec = {
  connector_type: "gmail",
  supports_oauth: true,
  credentials_schema: {},
} as ConnectorTypeSpec;

describe("connection consent review", () => {
  it("shows named resources, precise actions, and unattended access", () => {
    const html = renderToStaticMarkup(
      <ConnectionReview
        spec={spec}
        config={{
          label_ids: ["label-1"],
          resource_labels: { "label-1": "Bookkeeping" },
        }}
        access={{
          audience: "projects",
          project_ids: ["p1"],
          allowed_actions: ["read", "gmail.send"],
          background_enabled: true,
        }}
        projects={[{ id: "p1", name: "Accounts" }]}
        projectId="p1"
      />,
    );
    expect(html).toContain("Bookkeeping");
    expect(html).toContain("Read, Send email");
    expect(html).toContain("Unattended pipelines");
    expect(html).toContain("Allowed");
    expect(html).not.toContain("label-1");
  });
  it("discloses when an empty selection authorizes everything", () => {
    const html = renderToStaticMarkup(
      <ConnectionReview
        spec={spec}
        config={{ label_ids: [] }}
        access={{
          audience: "personal",
          project_ids: [],
          allowed_actions: ["read"],
          background_enabled: false,
        }}
        projects={[{ id: "p1", name: "Accounts" }]}
        projectId="p1"
      />,
    );
    expect(html).toContain("Everything authorized during sign-in");
    expect(html).toContain("Only me");
    // A personal login runs its owner's own scheduled pipelines.
    expect(html).toContain("Only my own");
  });
  it("asks for sign-in before source selection and skips credentials for reused accounts", () => {
    expect(connectorSetupStages(spec, "", {}).stages).toEqual([
      "account",
      "source",
      "review",
    ]);
    const keyed = {
      ...spec,
      connector_type: "s3",
      supports_oauth: false,
      credentials_schema: { required: ["key"] },
    } as ConnectorTypeSpec;
    expect(connectorSetupStages(keyed, "", {}).stages).toEqual([
      "source",
      "credentials",
      "access",
      "review",
    ]);
    expect(connectorSetupStages(keyed, "saved", {}).stages).toEqual([
      "source",
      "review",
    ]);
  });
  it("names each provider write operation, including removals", () => {
    expect(connectionActionLabel("hubspot.Contact.create")).toBe("Create Contact");
    expect(connectionActionLabel("salesloft.Person.update")).toBe("Update Person");
    expect(connectionActionLabel("salesloft.CadenceMembership.remove")).toBe(
      "Remove Cadence Membership",
    );
    expect(connectionActionLabel("example.Record.archive")).toBe("archive Record");
  });
  it("summarizes long permission lists behind a collapsible disclosure", () => {
    const html = renderToStaticMarkup(
      <ConnectionReview
        spec={{ ...spec, connector_type: "quickbooks", write_record_types: [] }}
        config={{ entities: ["Account", "Invoice"] }}
        access={{
          audience: "projects",
          project_ids: ["p1"],
          allowed_actions: [
            "read",
            "quickbooks.Account.create",
            "quickbooks.Bill.create",
            "quickbooks.Customer.create",
            "quickbooks.Invoice.create",
          ],
          background_enabled: true,
        }}
        projects={[{ id: "p1", name: "Heartland Leadership & Finance" }]}
        projectId="p1"
      />,
    );
    expect(html).toContain("Read + 4 write actions");
    expect(html).toContain("View all");
    expect(html).toContain("<details");
    expect(html).toContain("Create Invoice");
    expect(html).toContain("Unattended pipelines");
    expect(html).toContain("Allowed");
  });
});
