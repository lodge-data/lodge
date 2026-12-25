// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";

const harness = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  connectOAuthAccount: vi.fn(),
  toastSuccess: vi.fn(),
}));
vi.mock("sonner", () => ({ toast: { success: harness.toastSuccess } }));
vi.mock("@/api/client", () => ({ apiFetch: harness.apiFetch }));
vi.mock("@/modules/admin/connectors/ConnectorLogo", () => ({
  ConnectorLogo: () => null,
}));
vi.mock(
  "@/modules/admin/connectors/connectorSetup/connectOAuthAccount",
  () => ({ connectOAuthAccount: harness.connectOAuthAccount }),
);

import { ApiRequestError } from "@/api/response";
import type { ConnectorTypeSpec } from "@/api/types";
import { click, mount } from "@/components/ui/__tests__/mount";
import {
  loginsForAll,
  type LoginRequest,
  type LoginRequests,
  type OfferedLogin,
} from "../loginRequests";
import { LoginRequestsPanel } from "./LoginRequestsPanel";

const drive = {
  connector_type: "google_drive",
  display_name: "Google Drive",
  supports_oauth: true,
  credentials_schema: { properties: {} },
  write_record_types: [],
} as unknown as ConnectorTypeSpec;
const airtable = {
  connector_type: "airtable",
  display_name: "Airtable",
  supports_oauth: false,
  credentials_schema: { properties: { token: { type: "string" } } },
  write_record_types: [],
} as unknown as ConnectorTypeSpec;

function login(id: string, createdAt = "2026-11-11T15:09:00Z"): OfferedLogin {
  return { id, display_name: "Google Drive", created_at: createdAt };
}

function request(
  id: string,
  overrides: Partial<LoginRequest> = {},
): LoginRequest {
  return {
    id,
    connector_id: `c-${id}`,
    connector_name: `Folder ${id}`,
    connector_type: "google_drive",
    requested_by: { id: "u-mark", name: "Mark" },
    recipient: { id: "u-info", name: "Info" },
    created_at: "2026-11-09T00:00:00Z",
    logins: [],
    ...overrides,
  };
}

async function panel(requests: LoginRequests) {
  const onAnswered = vi.fn();
  const onConnectType = vi.fn();
  const { host } = await mount(
    <LoginRequestsPanel
      requests={requests}
      specs={
        new Map([drive, airtable].map((spec) => [spec.connector_type, spec]))
      }
      projectId="p1"
      oauthNext="/projects/p1/connections"
      onAnswered={onAnswered}
      onConnectType={onConnectType}
    />,
  );
  return { host, onAnswered, onConnectType };
}

const buttonIn = (host: HTMLElement, label: string) =>
  [...host.querySelectorAll("button")].find(
    (item) =>
      item.textContent === label || item.getAttribute("aria-label") === label,
  );

const fulfillCalls = () =>
  harness.apiFetch.mock.calls.filter(([url]) =>
    String(url).endsWith("/fulfill"),
  );

const incoming = (items: LoginRequest[]): LoginRequests => ({
  incoming: items,
  outgoing: [],
  can_ask: false,
});

describe("answering a sign-in request", () => {
  beforeEach(() => {
    harness.apiFetch.mockReset();
    harness.connectOAuthAccount.mockReset();
    harness.toastSuccess.mockReset();
  });

  it("renders nothing when no request is open", async () => {
    const { host } = await panel({ incoming: [], outgoing: [], can_ask: true });
    expect(host.textContent).toBe("");
  });

  it("groups one asker's sources into one card that offers only sign-in when no login fits", async () => {
    const { host } = await panel(incoming([request("r1"), request("r2")]));
    expect(host.querySelectorAll("article")).toHaveLength(1);
    expect(host.textContent).toContain(
      "Mark asked you to sign in to Google Drive",
    );
    expect(host.textContent).toContain("For Folder r1, Folder r2.");
    expect(
      [...host.querySelectorAll("button")].map((item) => item.textContent),
    ).toEqual(["Sign in with Google Drive", "Decline"]);
  });

  it("offers one login that fits every source as the one obvious choice", async () => {
    const { host } = await panel(
      incoming([
        request("r1", { logins: [login("own")] }),
        request("r2", { logins: [login("own")] }),
      ]),
    );
    expect(
      [...host.querySelectorAll("button")].map((item) => item.textContent),
    ).toEqual([
      "Use your Google Drive login",
      "Sign in with another account",
      "Decline",
    ]);
    expect(host.textContent).not.toContain("Signing in shares a new login");
  });

  it("offers only the logins that fit every source, told apart by when they were connected", () => {
    const shared = login("shared", "2026-11-11T15:09:00Z");
    const older = login("older", "2026-11-02T10:00:00Z");
    expect(
      loginsForAll([
        request("r1", { logins: [shared, login("only-r1"), older] }),
        request("r2", { logins: [older, shared] }),
      ]).map((item) => item.id),
    ).toEqual(["shared", "older"]);
    expect(
      loginsForAll([request("r1", { logins: [shared] }), request("r2")]),
    ).toEqual([]);
  });

  it("labels several fitting logins by when each was connected", async () => {
    const { host } = await panel(
      incoming([
        request("r1", {
          logins: [
            login("new", "2026-11-11T15:09:00Z"),
            login("old", "2026-11-02T10:00:00Z"),
          ],
        }),
      ]),
    );
    const labels = [...host.querySelectorAll("button")].map(
      (item) => item.textContent ?? "",
    );
    expect(
      labels.filter((label) => label.startsWith("Use your login from ")),
    ).toHaveLength(2);
    expect(new Set(labels).size).toBe(labels.length);
  });

  it("moves every source to the chosen login", async () => {
    harness.apiFetch.mockResolvedValue({});
    const { host, onAnswered } = await panel(
      incoming([
        request("r1", { logins: [login("own")] }),
        request("r2", { logins: [login("own")] }),
      ]),
    );
    await click(buttonIn(host, "Use your Google Drive login")!);
    expect(fulfillCalls()).toEqual([
      [
        "/connectors/login-requests/r1/fulfill",
        { method: "POST", body: JSON.stringify({ account_id: "own" }) },
      ],
      [
        "/connectors/login-requests/r2/fulfill",
        { method: "POST", body: JSON.stringify({ account_id: "own" }) },
      ],
    ]);
    expect(harness.toastSuccess).toHaveBeenCalledWith(
      "2 sources now use your login.",
    );
    expect(onAnswered).toHaveBeenCalledWith(true);
  });

  it("says to sign in again when a login stopped fitting since the list loaded", async () => {
    harness.apiFetch.mockResolvedValueOnce({}).mockRejectedValueOnce(
      new ApiRequestError({
        status: 409,
        message: "This login can do less",
        rawDetail: { reason: "reduced_access", lost: ["background"] },
      }),
    );
    const { host, onAnswered } = await panel(
      incoming([
        request("r1", { logins: [login("own")] }),
        request("r2", { logins: [login("own")] }),
      ]),
    );
    await click(buttonIn(host, "Use your Google Drive login")!);
    expect(host.querySelector("[role=alert]")?.textContent).toBe(
      "Folder r2: This login can no longer do everything this source needs. Sign in again.",
    );
    expect(harness.toastSuccess).not.toHaveBeenCalled();
    expect(onAnswered).toHaveBeenCalledWith(true);
  });

  it("names the source when a switch fails", async () => {
    harness.apiFetch.mockRejectedValueOnce(
      new Error("Reaches different files"),
    );
    const { host, onAnswered } = await panel(
      incoming([request("r1", { logins: [login("own")] })]),
    );
    await click(buttonIn(host, "Use your Google Drive login")!);
    expect(host.querySelector("[role=alert]")?.textContent).toBe(
      "Folder r1: Reaches different files",
    );
    expect(harness.toastSuccess).not.toHaveBeenCalled();
    expect(onAnswered).toHaveBeenCalled();
  });

  it("signs in with the provider, asking for what every source needs, then uses that login", async () => {
    harness.connectOAuthAccount.mockResolvedValueOnce("new-login");
    harness.apiFetch.mockResolvedValue({});
    const { host } = await panel(
      incoming([
        request("r1", {
          needs: { allowed_actions: ["read"], background: false },
        }),
        request("r2", {
          needs: {
            allowed_actions: ["read", "drive.file.update"],
            background: true,
          },
        }),
      ]),
    );
    expect(host.textContent).toContain(
      "Signing in shares a new login with this project. Lodge can read through it and also:",
    );
    expect(host.textContent).toContain(
      "Scheduled pipelines can use it while you are away.",
    );
    await click(buttonIn(host, "Sign in with Google Drive")!);
    expect(harness.connectOAuthAccount).toHaveBeenCalledWith(
      "google_drive",
      {
        project_id: "p1",
        config: {},
        next: "/projects/p1/connections",
        access: {
          audience: "projects",
          project_ids: ["p1"],
          allowed_actions: ["read", "drive.file.update"],
          background_enabled: true,
        },
      },
      expect.any(AbortSignal),
    );
    expect(
      fulfillCalls().map(([url, init]) => [
        url,
        JSON.parse(init.body).account_id,
      ]),
    ).toEqual([
      ["/connectors/login-requests/r1/fulfill", "new-login"],
      ["/connectors/login-requests/r2/fulfill", "new-login"],
    ]);
    expect(harness.toastSuccess).toHaveBeenCalledWith(
      "2 sources now use your login.",
    );
  });

  it("shows a failed provider sign-in without switching anything", async () => {
    harness.connectOAuthAccount.mockRejectedValueOnce(
      new Error("Popup blocked"),
    );
    const { host } = await panel(incoming([request("r1")]));
    await click(buttonIn(host, "Sign in with Google Drive")!);
    expect(host.querySelector("[role=alert]")?.textContent).toBe(
      "Popup blocked",
    );
    expect(fulfillCalls()).toEqual([]);
    expect(buttonIn(host, "Decline")?.disabled).toBe(false);
  });

  it("sends a key-based provider to its page to add a login", async () => {
    const { host, onConnectType } = await panel(
      incoming([request("r1", { connector_type: "airtable" })]),
    );
    await click(buttonIn(host, "Add your Airtable login")!);
    expect(onConnectType).toHaveBeenCalledWith("airtable");
  });

  it("declines every source in the card", async () => {
    harness.apiFetch.mockResolvedValue({});
    const { host, onAnswered } = await panel(
      incoming([request("r1"), request("r2")]),
    );
    await click(buttonIn(host, "Decline")!);
    expect(harness.apiFetch.mock.calls).toEqual([
      ["/connectors/login-requests/r1/decline", { method: "POST" }],
      ["/connectors/login-requests/r2/decline", { method: "POST" }],
    ]);
    expect(onAnswered).toHaveBeenCalledWith(false);
  });
});

describe("requests waiting on a teammate", () => {
  beforeEach(() => {
    harness.apiFetch.mockReset();
  });

  it("lists them and withdraws one", async () => {
    harness.apiFetch.mockResolvedValueOnce({});
    const { host, onAnswered } = await panel({
      incoming: [],
      outgoing: [request("r1")],
      can_ask: true,
    });
    expect(host.textContent).toContain(
      "Folder r1 (Google Drive): waiting for Info",
    );
    await click(buttonIn(host, "Withdraw the request for Folder r1")!);
    expect(harness.apiFetch).toHaveBeenCalledWith(
      "/connectors/login-requests/r1/cancel",
      { method: "POST" },
    );
    expect(onAnswered).toHaveBeenCalledWith(false);
  });

  it("keeps the row with the reason when withdrawing fails", async () => {
    harness.apiFetch.mockRejectedValueOnce(new Error("Already answered"));
    const { host, onAnswered } = await panel({
      incoming: [],
      outgoing: [request("r1")],
      can_ask: true,
    });
    await click(buttonIn(host, "Withdraw the request for Folder r1")!);
    expect(host.querySelector("[role=alert]")?.textContent).toBe(
      "Already answered",
    );
    expect(onAnswered).not.toHaveBeenCalled();
  });
});
