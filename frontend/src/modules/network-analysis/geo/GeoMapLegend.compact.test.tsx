// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { expect, it } from "vitest";
import { GeoMapLegend } from "./GeoMapLegend";

it("opens the compact key on request and keeps that preference on resize", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const aggregate = { kind: "clusters" as const, clusteredCount: 20, singletonCount: 1 };
  try {
    await act(async () => root.render(createElement(GeoMapLegend, { compact: true, aggregate })));
    const open = host.querySelector<HTMLButtonElement>('[data-testid="show-geo-map-legend"]');
    expect(open).not.toBeNull();
    await act(async () => open!.click());
    expect(host.querySelector('[data-testid="geo-map-legend"]')).not.toBeNull();
    await act(async () => root.render(createElement(GeoMapLegend, { compact: false, aggregate })));
    expect(host.querySelector('[data-testid="geo-map-legend"]')).not.toBeNull();
    await act(async () => root.render(createElement(GeoMapLegend, { compact: true, aggregate })));
    expect(host.querySelector('[data-testid="geo-map-legend"]')).not.toBeNull();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
  }
});
