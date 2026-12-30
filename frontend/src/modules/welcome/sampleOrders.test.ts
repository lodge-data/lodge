import { expect, it } from "vitest";

import { buildRequest } from "./model";
import { sampleOrders } from "./sampleOrders";

it("always has late orders and orders on time, whatever day it is", async () => {
  const today = new Date(2027, 1, 28);
  const [header, ...rows] = (await sampleOrders(today).text()).trim().split("\n");
  const width = header.split(",").length;
  expect(rows.every((row) => row.split(",").length === width)).toBe(true);
  const open = rows.map((row) => row.split(",")).filter((row) => row[6] !== "Delivered");
  expect(open.some((row) => row[4] < "2027-02-28")).toBe(true);
  expect(open.some((row) => row[4] > "2027-02-28" && row[5] <= row[4])).toBe(true);
  expect(rows.every((row) => /^\d{4}-\d{2}-\d{2}$/.test(row.split(",")[4]))).toBe(true);
});

it("asks for an app in the person's own words", () => {
  expect(buildRequest("Show me the late orders")).toMatch(/^Show me the late orders\.\n\nBuild this as an app/);
  expect(buildRequest("Which orders are late?")).toMatch(/^Which orders are late\?\n/);
});
