// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import { ReachPicker } from "./ReachPicker";
import { SelectionSummary } from "./SelectionSummary";
import { RESOURCE_PICKERS, canBrowseAccount, hasChosenItems, pickerFields } from "./resourcePickers";

const drive = RESOURCE_PICKERS.google_drive;

describe("who browses and who picks from a login's reach", () => {
  const owner = { is_owner: true, status: "active", resource_config: {} };
  it("lets the owner browse while setting up or when the login reaches everything", () => {
    expect(canBrowseAccount({ ...owner, status: "configuring" }, "google_drive")).toBe(true);
    expect(canBrowseAccount(owner, "google_drive")).toBe(true);
  });
  it("keeps everyone to the reach once the owner limited it, and others always", () => {
    expect(
      canBrowseAccount({ ...owner, resource_config: { folder_ids: ["F1"] } }, "google_drive"),
    ).toBe(false);
    expect(
      canBrowseAccount({ ...owner, resource_config: { drive_id: "D1" } }, "google_drive"),
    ).toBe(false);
    expect(canBrowseAccount({ ...owner, is_owner: false }, "google_drive")).toBe(false);
  });
  it("hides every picker-managed key from the plain settings form", () => {
    expect(pickerFields("google_drive")).toEqual(
      expect.arrayContaining(["folder_ids", "file_ids", "folder_id", "drive_id", "resource_labels"]),
    );
    expect(pickerFields("jira")).toEqual(
      expect.arrayContaining(["project_keys", "site_url"]),
    );
  });
});

describe("what will sync is always stated", () => {
  it("names the counts and says nothing else is read", () => {
    const html = renderToStaticMarkup(
      <SelectionSummary
        everything={false}
        picker={drive}
        providerName="Google Drive"
        items={["F1", "F2"]}
        files={["c"]}
        labels={{ F1: "Outreach", F2: "Rosters", c: "Plan.pdf" }}
      />,
    );
    expect(html).toContain(
      "Syncing 2 folders and 1 file. Nothing else in Google Drive is read.",
    );
    expect(html).toContain("Outreach");
    expect(html).toContain("Plan.pdf");
  });
  it("says so plainly when everything syncs", () => {
    const html = renderToStaticMarkup(
      <SelectionSummary
        everything
        picker={drive}
        providerName="Google Drive"
        items={[]}
        files={[]}
        labels={{}}
      />,
    );
    expect(html).toContain("Syncing everything this Google Drive login can see.");
  });
});

describe("choosing part of a login's reach", () => {
  it("offers exactly what the login reaches, by name, ticked as chosen", () => {
    const container = document.createElement("div");
    container.innerHTML = renderToStaticMarkup(
      <ReachPicker
        accountId="a1"
        projectId="p1"
        provider="slack"
        providerName="Slack"
        reach={{
          channel_ids: ["C1", "C2"],
          resource_labels: { C1: "ops", C2: "leads" },
        }}
        value={{ channel_ids: ["C2"] }}
        onChange={vi.fn()}
      />,
    );
    const rows = [...container.querySelectorAll("li label")].map((row) => [
      row.textContent,
      (row.querySelector("input") as HTMLInputElement).checked,
    ]);
    expect(rows).toEqual([
      ["ops", false],
      ["leads", true],
    ]);
    expect(container.textContent).toContain("Syncing 1 channel.");
  });
  it("explains who can narrow a teammate's everything-login", () => {
    const html = renderToStaticMarkup(
      <ReachPicker
        accountId="a1"
        projectId="p1"
        provider="google_drive"
        providerName="Google Drive"
        reach={{}}
        owner="Jonas Tilley"
        value={{}}
        onChange={vi.fn()}
      />,
    );
    expect(html).toContain("Only Jonas Tilley can browse their Google Drive");
  });
});

describe("whether a source has anything chosen", () => {
  it("counts Drive folders or files, which are saved as lists", () => {
    expect(hasChosenItems("google_drive", { folder_ids: ["F1"] })).toBe(true);
    expect(hasChosenItems("google_drive", { file_ids: ["S1"] })).toBe(true);
    expect(hasChosenItems("google_drive", { folder_ids: [], file_ids: [] })).toBe(false);
    // The retired single-folder key is not a Drive choice any more.
    expect(hasChosenItems("google_drive", { folder_id: "F1" })).toBe(false);
  });

  it("counts OneDrive's one folder", () => {
    expect(hasChosenItems("onedrive", { folder_id: "F1" })).toBe(true);
    expect(hasChosenItems("onedrive", { folder_id: "" })).toBe(false);
  });
});
