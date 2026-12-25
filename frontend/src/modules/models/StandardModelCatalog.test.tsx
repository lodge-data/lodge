// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";

import { setApiFetchTransport } from "@/api/client";
import type { ModelServingProfile } from "./api";
import { StandardModelCatalog } from "./StandardModelCatalog";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const host = document.createElement("div");
let root: ReturnType<typeof createRoot>;
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  setApiFetchTransport(null);
});

it("adds an available standard model with the permitted tenant profile", async () => {
  const calls: Array<{ url: string; body: string | null }> = [];
  setApiFetchTransport((url, init) => {
    calls.push({ url, body: typeof init?.body === "string" ? init.body : null });
    if (init?.method === "POST") return Promise.resolve(Response.json({ model_id: "bound-model" }));
    return Promise.resolve(Response.json([
      { id: "m1", name: "M1", role: "entity_extractor", available: true, unavailable_reason: null, permitted_serving_profile_ids: ["p1"] },
      { id: "m3", name: "M3", role: "resolution_scorer", available: false, unavailable_reason: "No compatible compute", permitted_serving_profile_ids: [] },
      { id: "m2", name: "M2", role: "entity_encoder", available: true, unavailable_reason: null, permitted_serving_profile_ids: [] },
    ]));
  });
  const onBound = vi.fn().mockResolvedValue(undefined);
  const profiles = [{ id: "p1", display_name: "Tenant GPU" }] as ModelServingProfile[];
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root.render(<StandardModelCatalog projectId="project" profiles={profiles} onBound={onBound} />));
  expect(host.textContent).toContain("M1");
  expect(host.textContent).toContain("No compatible compute");
  expect(host.textContent).not.toContain("M2");
  const buttons = host.querySelectorAll("button");
  expect(buttons[1].disabled).toBe(true);
  await act(async () => buttons[0].click());
  expect(JSON.parse(calls[1].body!)).toEqual({ serving_profile_id: "p1" });
  expect(calls[1].url).toContain("/projects/project/model-publications/m1/bindings");
  expect(onBound).toHaveBeenCalledWith("bound-model");
});
