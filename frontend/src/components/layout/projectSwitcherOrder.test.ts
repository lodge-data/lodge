import { describe, expect, it } from "vitest";
import { arrangeProjects } from "./projectSwitcherOrder";

const projects = [
  "women's rowing",
  "Bookkeeping",
  "F5Bot Leads",
  "coaches",
  "Lodge Ops",
  "BIOS alumni",
].map((name, index) => ({ id: `p${index}`, name }));

describe("arrangeProjects", () => {
  it("lists every project A-Z, ignoring case, when recents are off", () => {
    const { recent, rest } = arrangeProjects(projects, {
      query: "",
      recentIds: [],
      showRecent: false,
    });
    expect(recent).toEqual([]);
    expect(rest.map((p) => p.name)).toEqual([
      "BIOS alumni",
      "Bookkeeping",
      "coaches",
      "F5Bot Leads",
      "Lodge Ops",
      "women's rowing",
    ]);
  });

  it("puts the active and recently opened projects first, without repeating them", () => {
    const { recent, rest } = arrangeProjects(projects, {
      query: "",
      recentIds: ["p4", "p2", "missing", "p4"],
      activeId: "p2",
      showRecent: true,
    });
    expect(recent.map((p) => p.name)).toEqual(["F5Bot Leads", "Lodge Ops"]);
    expect(rest.map((p) => p.id)).not.toContain("p2");
    expect(rest).toHaveLength(4);
  });

  it("filters by name across every project when searching", () => {
    const { recent, rest } = arrangeProjects(projects, {
      query: " ROW ",
      recentIds: ["p2"],
      activeId: "p2",
      showRecent: true,
    });
    expect(recent).toEqual([]);
    expect(rest.map((p) => p.name)).toEqual(["women's rowing"]);
  });
});
