// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { parseJsonContainer } from "@/lib/jsonContainer";
import { JsonTree } from "./json-tree";
import { click, mount } from "./__tests__/mount";

describe("parseJsonContainer", () => {
  it("parses objects and arrays only", () => {
    expect(parseJsonContainer(' [{"a": 1}] ')).toEqual([{ a: 1 }]);
    expect(parseJsonContainer('{"b": null}')).toEqual({ b: null });
    expect(parseJsonContainer("42")).toBeNull();
    expect(parseJsonContainer('"text"')).toBeNull();
    expect(parseJsonContainer("{not json")).toBeNull();
    expect(parseJsonContainer("Harbor Cryotherapy")).toBeNull();
  });
});

describe("JsonTree", () => {
  const value = [
    {
      project: { name: "Main Sponsor Board" },
      section: { name: "Signed" },
    },
  ];

  it("opens the first levels and collapses deeper ones", async () => {
    const { host } = await mount(<JsonTree value={value} />);
    expect(host.textContent).toContain("project");
    // Depth 2 starts closed, so the board name is behind a summary.
    expect(host.textContent).not.toContain("Main Sponsor Board");
    expect(host.textContent).toContain("1 field");
  });

  it("shows a long list a page at a time", async () => {
    const many = Array.from({ length: 250 }, (_, index) => index);
    const { host } = await mount(<JsonTree value={many} />);
    expect(host.textContent).toContain("99: 99");
    expect(host.textContent).not.toContain("100: 100");
    const more = [...host.querySelectorAll("button")].find((button) =>
      button.textContent?.startsWith("Show 100 more"),
    )!;
    expect(more.textContent).toContain("of 150 left");
    await click(more);
    expect(host.textContent).toContain("199: 199");
    expect(host.textContent).not.toContain("200: 200");
    expect(host.textContent).toContain("Show 50 more");
  });

  it("expands and collapses a node on click", async () => {
    const { host } = await mount(<JsonTree value={value} />);
    const project = [...host.querySelectorAll("button")].find((button) =>
      button.textContent?.startsWith("project"),
    )!;
    expect(project.getAttribute("aria-expanded")).toBe("false");
    await click(project);
    expect(project.getAttribute("aria-expanded")).toBe("true");
    expect(host.textContent).toContain('"Main Sponsor Board"');
    await click(project);
    expect(host.textContent).not.toContain("Main Sponsor Board");
  });
});
