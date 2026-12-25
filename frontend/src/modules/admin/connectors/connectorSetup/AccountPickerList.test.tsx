import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

vi.mock("@/lib/i18n", async (original) => ({
  ...(await original<typeof import("@/lib/i18n")>()),
  defineSourceText: (text: string, values?: Record<string, string>) =>
    text.replace(/\{(\w+)\}/g, (match, key: string) => values?.[key] ?? match),
}));

import { AccountPickerList, RebindBrokenOffer } from "./AccountPickerList";
import type { ConnectedAccount } from "./types";

function makeAccount(overrides: Partial<ConnectedAccount>): ConnectedAccount {
  return {
    id: "acc-1",
    display_name: "Google Drive",
    connector_type: "google_drive",
    status: "active",
    is_owner: true,
    owner_name: "Alma",
    provider_login: "info@acme.example",
    audience: "projects",
    project_ids: ["p1"],
    allowed_actions: ["read"],
    background_enabled: true,
    resource_config: {},
    ...overrides,
  };
}

describe("AccountPickerList", () => {
  it("deduplicates repeated provider logins, totals usage, marks recommended, and puts new-account last", () => {
    const accounts = [
      makeAccount({ id: "acc-1", provider_login: "info@acme.example", owner_name: "Mark", is_owner: false }),
      makeAccount({ id: "acc-2", provider_login: "Info@Acme.example", owner_name: "Alma", is_owner: true }),
      makeAccount({ id: "acc-3", provider_login: "sgrove@acme.example", owner_name: "Selma", is_owner: false }),
    ];
    const usage = new Map([
      ["acc-1", 2],
      ["acc-2", 1],
    ]);
    const html = renderToStaticMarkup(
      <AccountPickerList
        accounts={accounts}
        providerName="Google Drive"
        selectedId="acc-2"
        usageCounts={usage}
        onSelect={vi.fn()}
      />,
    );
    // Deduplicated to one info@ row (case-insensitive) + one sgrove@ row + "Sign in with a different..."
    expect(html.match(/info@acme\.example/gi)?.length).toBe(1);
    expect(html).toContain("Used by 3 connections");
    expect(html).toContain("Recommended");
    expect(html).toContain("sgrove@acme.example");
    expect(html).toContain("Sign in with a different Google Drive account");
    expect(html.indexOf("sgrove@acme.example")).toBeLessThan(
      html.indexOf("Sign in with a different Google Drive account"),
    );
  });

  it("folds unnamed legacy logins behind a disclosure when named accounts exist", () => {
    const accounts = [
      makeAccount({ id: "acc-1", provider_login: "info@acme.example" }),
      makeAccount({ id: "acc-2", provider_login: null, display_name: "Old Drive 1" }),
      makeAccount({ id: "acc-3", provider_login: null, display_name: "Old Drive 2" }),
    ];
    const html = renderToStaticMarkup(
      <AccountPickerList
        accounts={accounts}
        providerName="Google Drive"
        selectedId="acc-1"
        onSelect={vi.fn()}
      />,
    );
    expect(html).toContain("info@acme.example");
    expect(html).toContain("2 older logins without a recorded email");
    expect(html).toContain("<details");
  });
});

describe("RebindBrokenOffer", () => {
  it("offers one click to point broken connections at the new login without re-picking", () => {
    const html = renderToStaticMarkup(
      <RebindBrokenOffer
        connections={[
          { id: "c1", display_name: "Acme shared source sheets" },
          { id: "c2", display_name: "Acme Service Requests" },
        ]}
        providerLogin="info@acme.example"
        busy={false}
        error={null}
        onUseForBroken={vi.fn()}
        onPickNewInstead={vi.fn()}
      />,
    );
    expect(html).toContain("2 existing connections here can&#x27;t read their files.");
    expect(html).toContain("Switch them to info@acme.example");
    expect(html).toContain("Acme shared source sheets");
    expect(html).toContain("Acme Service Requests");
    expect(html).toContain("Use this login for the 2 connections that can&#x27;t read their files");
    expect(html).toContain("Bring in new data instead");
  });
});
