// @vitest-environment jsdom
import { act } from "react";
import { renderToString } from "react-dom/server";
import { NodeSummaryPopover } from "./NodeSummaryPopover";
import { createRoot, type Root } from "react-dom/client";
import { beforeEach, afterEach, expect, it, vi } from "vitest";
import { NodeCardPrefetch } from "./NodeCardPrefetch";
import { useNodeCardIntent } from "./nodeCardIntent";
import { forgetEntityReads } from "./entityReadCache";
import { readEntitySummary } from "./entityDetailReads";
import { invalidateApiReads } from "@/api/readScope";
const api = vi.hoisted(() => ({apiFetch: vi.fn()}));
vi.mock("@/api/client", () => api);
let intent: ReturnType<typeof useNodeCardIntent>;
function Probe() { intent = useNodeCardIntent(); return null; }
let root: Root, host: HTMLDivElement;
beforeEach(async () => {
  vi.useFakeTimers(); forgetEntityReads(); api.apiFetch.mockReset();
  api.apiFetch.mockResolvedValue({entity_type:"person"});
  Object.assign(globalThis, {IS_REACT_ACT_ENVIRONMENT:true});
  host = document.createElement("div"); root = createRoot(host);
  await act(async () => root.render(<NodeCardPrefetch projectId="p1" options={{default:{brief:{score_property:"risk"}}}} typeCards={new Map()}><Probe /></NodeCardPrefetch>));
});
afterEach(async () => {
  await act(async () => root.unmount()); host.remove();
  vi.useRealTimers(); Object.assign(globalThis, {IS_REACT_ACT_ENVIRONMENT:false});
});
it("prepares only the resting result's fields and full configured brief", async () => {
  intent("first", "person"); await vi.advanceTimersByTimeAsync(50);
  intent("second", "person"); await vi.advanceTimersByTimeAsync(75);
  expect(api.apiFetch).toHaveBeenCalledTimes(2);
  expect(api.apiFetch.mock.calls.every(([path]) => path.includes("/second"))).toBe(true);
  expect(api.apiFetch.mock.calls.some(([path]) => path.includes("/brief?") && path.includes("score_property=risk"))).toBe(true);
});
it("cancels pending preparation when leaving a mark", async () => {
  intent("first"); intent(null); await vi.advanceTimersByTimeAsync(100);
  expect(api.apiFetch).not.toHaveBeenCalled();
});
it("keeps one preparation in flight and prepares only the latest resting mark next", async () => {
  let release!: (value: unknown) => void;
  api.apiFetch.mockReturnValue(new Promise(resolve => { release = resolve; }));
  intent("first", "person"); await vi.advanceTimersByTimeAsync(75);
  intent("second", "person"); await vi.advanceTimersByTimeAsync(75);
  intent("third", "person"); await vi.advanceTimersByTimeAsync(75);
  expect(api.apiFetch).toHaveBeenCalledTimes(2);
  api.apiFetch.mockResolvedValue({entity_type:"person"});
  release({entity_type:"person"}); await vi.advanceTimersByTimeAsync(0);
  expect(api.apiFetch).toHaveBeenCalledTimes(4);
  expect(api.apiFetch.mock.calls.slice(2).every(([path]) => path.includes("/third"))).toBe(true);
});
it.each(["leave", "scope", "unmount", "failure"])("drops obsolete waiting preparations after %s", async reason => {
  let release!: (value: unknown) => void;
  let reject!: (error: Error) => void;
  api.apiFetch.mockReturnValue(new Promise((resolve, fail) => { release = resolve; reject = fail; }));
  intent("first", "person"); await vi.advanceTimersByTimeAsync(75);
  intent("second", "person"); await vi.advanceTimersByTimeAsync(75);
  if (reason === "leave" || reason === "failure") intent(null);
  if (reason === "scope") invalidateApiReads();
  if (reason === "unmount") await act(async () => root.render(null));
  if (reason === "failure") reject(new Error("First preparation failed"));
  else release({entity_type:"person"});
  await vi.advanceTimersByTimeAsync(0);
  expect(api.apiFetch).toHaveBeenCalledTimes(2);
});
it("starts the latest preparation even if the earlier one fails", async () => {
  let reject!: (error: Error) => void;
  api.apiFetch.mockReturnValue(new Promise((_resolve, fail) => { reject = fail; }));
  intent("first", "person"); await vi.advanceTimersByTimeAsync(75);
  intent("second", "person"); await vi.advanceTimersByTimeAsync(75);
  api.apiFetch.mockResolvedValue({entity_type:"person"});
  reject(new Error("First preparation failed")); await vi.advanceTimersByTimeAsync(0);
  expect(api.apiFetch).toHaveBeenCalledTimes(4);
  expect(api.apiFetch.mock.calls.slice(2).every(([path]) => path.includes("/second"))).toBe(true);
});
it("waits for the other section after one speculative section fails", async () => {
  let release!: (value: unknown) => void;
  api.apiFetch.mockImplementation((path: string) => path.includes("/brief?")
    ? new Promise(resolve => { release = resolve; }) : Promise.reject(new Error("Summary failed")));
  intent("first", "person"); await vi.advanceTimersByTimeAsync(75);
  intent("second", "person"); await vi.advanceTimersByTimeAsync(75);
  expect(api.apiFetch).toHaveBeenCalledTimes(2);
  api.apiFetch.mockResolvedValue({entity_type:"person"});
  release({entity_type:"person"}); await vi.advanceTimersByTimeAsync(0);
  expect(api.apiFetch).toHaveBeenCalledTimes(4);
});
it("lets a click read immediately while another mark is being prepared", async () => {
  api.apiFetch.mockReturnValue(new Promise(() => {}));
  intent("first", "person"); await vi.advanceTimersByTimeAsync(75);
  void readEntitySummary("clicked", "p1");
  expect(api.apiFetch).toHaveBeenCalledTimes(3);
  expect(api.apiFetch.mock.calls[2][0]).toContain("/clicked?");
});
it("does not launch a previous scope's pending request after a branch or sign-in change", async () => {
  intent("first"); invalidateApiReads(); await vi.advanceTimersByTimeAsync(100);
  expect(api.apiFetch).not.toHaveBeenCalled();
});

it("does not prepare hidden statistics when no graph node is available", async () => {
  await act(async () => root.render(<NodeCardPrefetch projectId="p1" options={{default:{stats:false, brief:{}}}} typeCards={new Map()}><Probe /></NodeCardPrefetch>));
  intent("subject", "person"); await vi.advanceTimersByTimeAsync(75);
  expect(api.apiFetch).toHaveBeenCalledTimes(2);
  expect(api.apiFetch.mock.calls.some(([path]) => path.includes("include_metrics=false"))).toBe(true);
});
it("uses the prepared brief for visible connection statistics", async () => {
  await act(async () => root.render(<NodeCardPrefetch projectId="p1" options={{default:{brief:{}}}} typeCards={new Map()}><Probe /></NodeCardPrefetch>));
  intent("subject", "person"); await vi.advanceTimersByTimeAsync(75);
  expect(api.apiFetch).toHaveBeenCalledTimes(2);
  expect(api.apiFetch.mock.calls.some(([path]) => path.endsWith("relationship_limit=4&include_relationships=false"))).toBe(false);
});
it("prepares connections and their complete total without projection statistics", async () => {
  await act(async () => root.render(<NodeCardPrefetch projectId="p1" options={null} typeCards={new Map()}><Probe /></NodeCardPrefetch>));
  intent("subject", "person"); await vi.advanceTimersByTimeAsync(75);
  expect(api.apiFetch).toHaveBeenCalledTimes(2);
  expect(api.apiFetch.mock.calls.some(([path]) => path.endsWith("relationship_limit=4&include_metrics=false"))).toBe(true);
});

it.each(["summary", "brief"])("keeps the complete prepared card ready when its %s takes longer than the sharing window", async (section) => {
  const summary = {
    id:"subject",entity_type:"person",canonical_name:"Prepared record",profile:null,
    properties:{memo:"Prepared property"},context_summary:"",mention_count:3,
    source_documents:[],relationships:[],metrics:{degree:0,pagerank:0,betweenness:0,community:0},
  };
  const brief = {
    id:"subject",entity_type:"person",canonical_name:"Prepared record",as_of:"2026-01-01T00:00:00Z",
    score:null,learned_scores:[],relationships:[],relationships_total:9,
    activity:{active:[],recent_count:0},signals:[],signal_days:7,timed_types:[],
  };
  api.apiFetch.mockImplementation((path: string) => {
    const isBrief = path.includes("/brief?");
    const value = isBrief ? brief : summary;
    return isBrief === (section === "brief")
      ? new Promise(resolve => setTimeout(() => resolve(value),3000)) : Promise.resolve(value);
  });
  intent("subject","person");
  await vi.advanceTimersByTimeAsync(3075);
  const html = renderToString(<NodeSummaryPopover nodeId="subject" projectId="p1" node={undefined} x={10} y={10}
    canOpenDetails={false} onOpenDetails={()=>{}} onClose={()=>{}}
    cardOptions={{default:{fields:["memo"],brief:{score_property:"risk"}}}} />);
  expect(html).toContain("Prepared record");
  expect(html).toContain("Prepared property");
  expect(html).toContain('data-testid="node-summary-brief"');
  const text = document.createElement("div");text.innerHTML=html;
  expect(text.textContent).toContain("9 connections");
  expect(html).not.toContain('data-testid="node-summary-skeleton"');
  expect(api.apiFetch).toHaveBeenCalledTimes(2);
});
