import { describe, expect, it } from "vitest";

import { parseLoginIdentityChanged } from "@/api/loginIdentityChanged";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import {
  differentAccounts,
  groupByProviderAccount,
  mismatchFromChange,
  mismatchFromQuery,
  previousLogin,
} from "./loginIdentity";

function login(id: string, provider_login: string | null, extra: Partial<ConnectedAccount> = {}) {
  return {
    id,
    display_name: "Google Drive",
    connector_type: "google_drive",
    status: "active",
    is_owner: false,
    resource_config: {},
    audience: "projects",
    project_ids: [],
    allowed_actions: [],
    background_enabled: false,
    provider_login,
    ...extra,
  } as ConnectedAccount;
}

describe("mismatchFromQuery", () => {
  it("reads the refused sign-in the OAuth callback describes", () => {
    const params = new URLSearchParams({
      connection_account: "a1",
      login_type: "google_drive",
      login_mismatch: "sgrove@example.com",
      expected_login: "info@example.com",
      retry_flag: "enable_sheets_update",
    });

    expect(mismatchFromQuery(params)).toEqual({
      via: "sign-in",
      accountId: "a1",
      connectorType: "google_drive",
      signedInAs: "sgrove@example.com",
      expected: "info@example.com",
      retryFlag: "enable_sheets_update",
    });
    expect(mismatchFromQuery(new URLSearchParams({ connection_account: "a1" }))).toBeNull();
  });
});

describe("mismatchFromChange", () => {
  it("names the login or the connection the refused key was for", () => {
    const change = parseLoginIdentityChanged({
      reason: "login_identity_changed",
      target_kind: "account",
      target_id: "a1",
      connector_type: "twilio",
      old_identity: "Twilio account AC1",
      new_identity: "Twilio account AC2",
      pending_id: "held",
    });

    expect(change && mismatchFromChange(change)).toMatchObject({
      via: "key",
      accountId: "a1",
      connectionId: null,
      pendingId: "held",
    });
    expect(parseLoginIdentityChanged({ reason: "reduced_access" })).toBeNull();
  });
});

describe("groupByProviderAccount", () => {
  it("lists logins that sign in as the same account together", () => {
    const groups = groupByProviderAccount([
      login("a", "info@example.com"),
      login("b", "sgrove@example.com"),
      login("c", "INFO@example.com"),
      login("d", null),
    ]);

    expect(groups.map((group) => group.accounts.map((item) => item.id))).toEqual([
      ["a", "c"],
      ["b"],
      ["d"],
    ]);
  });
});

describe("previousLogin and differentAccounts", () => {
  it("uses the account the login read as before its switch", () => {
    const accounts = [login("a", "sgrove@example.com", { previous_provider_login: "info@example.com" })];

    expect(previousLogin(accounts, { account_id: "a", previous_provider_login: null })).toBe(
      "info@example.com",
    );
    expect(previousLogin(accounts, { account_id: null, previous_provider_login: null })).toBeUndefined();
    expect(differentAccounts("a@x.com", "A@X.com")).toBe(false);
    expect(differentAccounts("a@x.com", null)).toBe(false);
    expect(differentAccounts("a@x.com", "b@x.com")).toBe(true);
  });
});
