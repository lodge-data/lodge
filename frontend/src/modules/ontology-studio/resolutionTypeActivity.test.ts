import { expect, it } from "vitest";
import {
  busiestResolutionType,
  rankResolutionTypes,
  withActivityTypes,
  type ResolutionTypeActivity,
} from "./resolutionTypeActivity";

const options = [
  { name: "*", label: "Any object type" },
  { name: "agreement", label: "Agreement" },
  { name: "person", label: "Person" },
  { name: "team", label: "Team" },
  { name: "venue", label: "Venue" },
];

function ready(
  pendingByType: Record<string, number>,
  activeRunByType: Record<string, string> = {},
): ResolutionTypeActivity {
  return { status: "ready", pendingByType, activeRunByType };
}

it("orders busy types by pending count, then by an active run, then by label", () => {
  const { busy, rest } = rankResolutionTypes(
    options,
    ready(
      { team: 5, venue: 5, person: 900 },
      { venue: "queued", agreement: "running" },
    ),
  );

  expect(busy.map((option) => option.name)).toEqual([
    "person",
    "venue",
    "team",
    "agreement",
  ]);
  expect(rest.map((option) => option.name)).toEqual(["*"]);
});

it("keeps the alphabetical order with any-type last while counts load", () => {
  const { busy, rest } = rankResolutionTypes(options, { status: "loading" });

  expect(busy).toEqual([]);
  expect(rest.map((option) => option.label)).toEqual([
    "Agreement",
    "Person",
    "Team",
    "Venue",
    "Any object type",
  ]);
});

it("has no busiest type when nothing is pending or running", () => {
  expect(busiestResolutionType(options, ready({}))).toBeNull();
  expect(busiestResolutionType(options, ready({ team: 1 }))).toBe("team");
});

it("adds types that hold queue work but are missing from the schema list, once", () => {
  const label = (name: string) => ({ name, label: name });
  const merged = withActivityTypes(
    options,
    ready({ legacy: 3, person: 1 }, { legacy: "running" }),
    label,
  );

  expect(merged.slice(options.length)).toEqual([
    { name: "legacy", label: "legacy" },
  ]);
  expect(withActivityTypes(options, { status: "loading" }, label)).toBe(
    options,
  );
});
