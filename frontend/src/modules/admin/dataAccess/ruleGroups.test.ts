import { expect, it } from "vitest";
import type { SavedRule, SharedItem } from "./api";
import { sharedGroups, sharedItemTitle } from "./ruleGroups";

const rule = (
  id: string,
  name: string,
  item: SharedItem | null,
): SavedRule => ({
  id,
  name,
  kind: "grant",
  definition: { kind: "grant", selector: { source: "direct" }, scopes: [] },
  enabled: true,
  version: 1,
  applied_version: 1,
  application: null,
  shared_item: item,
});

const boards: SharedItem = {
  kind: "app_workspace",
  kind_label: "App",
  id: "b",
  name: "Game Prep Boards",
};
const games: SharedItem = {
  kind: "spreadsheet_workspace",
  kind_label: "Spreadsheet",
  id: "g",
  name: "games",
};
const hidden: SharedItem = {
  kind: "file",
  kind_label: "File",
  id: "h",
  name: null,
};

it("puts each shared item's rules in one group titled by the item", () => {
  const groups = sharedGroups([
    rule("1", "Shared with J Tilley", games),
    rule("2", "Shared with mark", boards),
    rule("3", "Editing shared with mark", boards),
    rule("4", "Coaches see rosters", null),
  ]);
  expect(
    groups.map((group) => [group.title, group.items.map((r) => r.id)]),
  ).toEqual([
    ["Shared: Game Prep Boards (App)", ["2", "3"]],
    ["Shared: games (Spreadsheet)", ["1"]],
  ]);
  expect(new Set(groups.map((group) => group.key)).size).toBe(2);
});

it("never shows an id for an item the reader cannot open", () => {
  expect(sharedItemTitle(hidden)).toBe("A file you can't open");
});

it("lists items the reader can't open after the named ones", () => {
  const groups = sharedGroups([
    rule("1", "Shared with J Tilley", hidden),
    rule("2", "Shared with mark", games),
  ]);
  expect(groups.map((group) => group.title)).toEqual([
    "Shared: games (Spreadsheet)",
    "Shared: A file you can't open",
  ]);
});
