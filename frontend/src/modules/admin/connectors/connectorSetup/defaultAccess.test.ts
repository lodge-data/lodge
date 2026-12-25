import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/i18n", async (original) => ({
  ...(await original<typeof import("@/lib/i18n")>()),
  defineSourceText: (text: string, values?: Record<string, string>) =>
    text.replace(/\{(\w+)\}/g, (match, key: string) => values?.[key] ?? match),
}));

import { defaultAccessSummary, defaultConnectionAccess } from "./defaultAccess";

describe("defaultConnectionAccess", () => {
  it("enables reads, all write-back actions, unattended schedules, and project scope by default", () => {
    const access = defaultConnectionAccess({
      projectId: "proj-1",
      supportedActions: ["read", "google_drive.Row.update"],
    });
    expect(access).toEqual({
      audience: "projects",
      project_ids: ["proj-1"],
      allowed_actions: ["read", "google_drive.Row.update"],
      background_enabled: true,
    });
  });

  it("respects tenant policies that disallow sharing, writes, or unattended background runs", () => {
    const restricted = defaultConnectionAccess({
      projectId: "proj-1",
      supportedActions: ["read", "google_drive.Row.update"],
      policy: {
        allow_personal: true,
        allow_sharing: false,
        allow_writes: false,
        allow_background: false,
      },
    });
    expect(restricted).toEqual({
      audience: "personal",
      project_ids: [],
      allowed_actions: ["read"],
      background_enabled: false,
    });
  });

  it("keeps explicitly required actions even when policy write defaults are off", () => {
    const access = defaultConnectionAccess({
      projectId: "proj-1",
      supportedActions: ["read", "asana.Task.update"],
      requiredActions: ["asana.Task.update"],
      policy: {
        allow_personal: true,
        allow_sharing: true,
        allow_writes: false,
        allow_background: false,
      },
    });
    expect(access.allowed_actions).toEqual(["read", "asana.Task.update"]);
    expect(access.background_enabled).toBe(false);
  });
});

describe("defaultAccessSummary", () => {
  it("describes write-capable scheduled project defaults in plain language", () => {
    const access = defaultConnectionAccess({
      projectId: "proj-1",
      supportedActions: ["read", "google_drive.Row.update"],
    });
    const summary = defaultAccessSummary({
      spec: { connector_type: "google_drive", display_name: "Google Drive" },
      access,
      projectName: "Acme Operations",
      supportedActions: ["read", "google_drive.Row.update"],
    });
    expect(summary.sentence).toContain("keeps Google Drive updated when you edit in Lodge");
    expect(summary.sentence).toContain("syncs on schedule");
    expect(summary.sentence).toContain("Only Acme Operations can use it");
    expect(summary.adminNote).toBeNull();
  });

  it("adds an organization admin note for Google Directory write permissions", () => {
    const access = defaultConnectionAccess({
      projectId: "proj-1",
      supportedActions: ["read", "google_directory.User.update"],
    });
    const summary = defaultAccessSummary({
      spec: { connector_type: "google_directory", display_name: "Google Directory" },
      access,
      projectName: "Plant",
      supportedActions: ["read", "google_directory.User.update"],
    });
    expect(summary.adminNote).toContain("organization admin account");
  });

  it("notes when write-back is turned off on a write-capable connector", () => {
    const summary = defaultAccessSummary({
      spec: { connector_type: "asana", display_name: "Asana" },
      access: {
        audience: "projects",
        project_ids: ["proj-1"],
        allowed_actions: ["read"],
        background_enabled: true,
      },
      projectName: "Plant",
      supportedActions: ["read", "asana.Task.update"],
    });
    expect(summary.sentence).toContain("Write-back is off.");
  });
});
