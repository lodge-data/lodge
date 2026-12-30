import { expect, it } from "vitest";

import { connectionsAsked } from "./connectionsAsked";

it("turns a connect link into the system to connect", () => {
  expect(
    connectionsAsked(
      "I can build it once the sheet is here.\n\nPlease open [Connections]( /projects/p1/connections?type=google_drive), then let me know.",
    ),
  ).toEqual(["google_drive"]);
});

it("reads links wrapped in a page address, once per system", () => {
  const link = (type: string) =>
    `[x](/projects/p1/research?agent=closed&page=%2Fprojects%2Fp1%2Fconnections%3Ftype%3D${type})`;
  expect(connectionsAsked(`${link("slack")} ${link("hubspot")} ${link("slack")}`)).toEqual([
    "slack",
    "hubspot",
  ]);
});

it("finds nothing in an ordinary reply", () => {
  expect(connectionsAsked("Which column is the date?")).toEqual([]);
});
