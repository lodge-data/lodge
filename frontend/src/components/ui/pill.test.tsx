// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { Pill } from "./pill";
import { mount, query } from "./__tests__/mount";

describe("Pill", () => {
  it("defaults to the neutral tone", async () => {
    const { host } = await mount(<Pill>Draft</Pill>);
    expect(query(host, "span").className).toContain("bg-muted");
  });

  it("tints by tone and carries no dot", async () => {
    const { host } = await mount(<Pill tone="danger">Blocked</Pill>);
    const pill = query(host, "span");
    expect(pill.className).toContain("text-destructive");
    expect(pill.children).toHaveLength(0);
    expect(pill.textContent).toBe("Blocked");
  });

  it("keeps its named text size next to the tone's text color", async () => {
    const { host } = await mount(<Pill tone="accent">Live</Pill>);
    const pill = query(host, "span");
    expect(pill.className).toContain("text-caption");
    expect(pill.className).toContain("text-primary");
  });
});
