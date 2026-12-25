// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { DensityProvider } from "./density";
import {
  SkeletonCards,
  SkeletonDetail,
  SkeletonRows,
} from "./skeleton-patterns";
import { mount, query } from "./__tests__/mount";

describe("skeleton patterns", () => {
  it("announce once and hide their blocks", async () => {
    const { host } = await mount(
      <SkeletonRows label="Loading Library" count={3} />,
    );
    const status = query(host, '[role="status"]');
    expect(status.getAttribute("aria-label")).toBe("Loading Library");
    expect(status.children).toHaveLength(3);
    expect(host.querySelectorAll('[aria-hidden="true"]').length).toBe(6);
  });

  it("match the row height of the density", async () => {
    const { host } = await mount(
      <DensityProvider density="compact">
        <SkeletonRows label="Loading" count={1} />
      </DensityProvider>,
    );
    expect(query(host, '[role="status"] > div').className).toContain("h-8");
  });

  it("draw cards and list/detail layouts", async () => {
    const { host } = await mount(
      <>
        <SkeletonCards label="Loading grid" count={2} />
        <SkeletonDetail label="Loading roles" />
      </>,
    );
    const [cards, detail] = host.querySelectorAll('[role="status"]');
    expect(cards.children).toHaveLength(2);
    expect(detail.getAttribute("aria-label")).toBe("Loading roles");
  });
});
