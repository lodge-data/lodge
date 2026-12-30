import { expect, it } from "vitest";

import { connectionsAsked } from "./connectionsAsked";

it("turns a connect link into the system to connect and drops the directions", () => {
  expect(
    connectionsAsked(
      "I can build it once the sheet is here.\n\nPlease open [Connections]( /projects/p1/connections?type=google_drive), then let me know.\n\nOr upload it.",
    ),
  ).toEqual({
    types: ["google_drive"],
    rest: "I can build it once the sheet is here.\n\nOr upload it.",
  });
});

it("reads links wrapped in a page address, once per system", () => {
  const link = (type: string) =>
    `[x](/projects/p1/research?agent=closed&page=%2Fprojects%2Fp1%2Fconnections%3Ftype%3D${type})`;
  expect(connectionsAsked(`${link("slack")} ${link("hubspot")} ${link("slack")}`).types).toEqual([
    "slack",
    "hubspot",
  ]);
});

it("leaves an ordinary reply alone", () => {
  expect(connectionsAsked("Which column is the date?")).toEqual({
    types: [],
    rest: "Which column is the date?",
  });
});
