// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => api);
import { WorkspaceEntityFilters } from "./WorkspaceEntityFilters";

let root: Root, host: HTMLDivElement;
const changed = vi.fn();
const value = { entityTypes: ["hazard"], propertyFilters: {} };
const payload = { entity_types: [{ name: "hazard", count: 5 }], filterable_properties: [], filter_format: "" };
const toggle = () => document.querySelector<HTMLButtonElement>('[data-testid="filter-entity-toggle"]')!;
beforeEach(() => {
  api.apiFetch.mockReset(); changed.mockReset();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
});
const render = async () => { await act(async () => root.render(createElement(WorkspaceEntityFilters, { projectId: "p", value, onChange: changed }))); };
const click = async () => { await act(async () => toggle().click()); };

it("renders and removes active chips without reading closed-menu metadata", async () => {
  await render(); expect(host.textContent).toContain("hazard");
  expect(api.apiFetch).not.toHaveBeenCalled();
  const remove = host.querySelector<HTMLButtonElement>('button[aria-label^="Remove"]')!;
  await act(async () => remove.click());
  expect(changed).toHaveBeenCalledWith({ entityTypes: [], propertyFilters: {} });
  expect(api.apiFetch).not.toHaveBeenCalled();
});
it("loads metadata on first open and reuses it when reopened", async () => {
  api.apiFetch.mockResolvedValue(payload); await render(); await click();
  expect(api.apiFetch).toHaveBeenCalledTimes(1);
  expect(api.apiFetch.mock.calls[0][0]).toContain("include_property_stats=false");
  await click(); await click(); expect(api.apiFetch).toHaveBeenCalledTimes(1);
});
it("shows a metadata failure and allows retry after opening", async () => {
  api.apiFetch.mockRejectedValueOnce(new Error("Unavailable")).mockResolvedValue(payload);
  await render(); await click(); expect(document.body.textContent).toContain("Unavailable");
  const retry = [...document.querySelectorAll('button')].find(button => button.textContent === "Retry")!;
  await act(async () => retry.click()); expect(api.apiFetch).toHaveBeenCalledTimes(2);
  expect(document.body.textContent).not.toContain("Unavailable");
});
