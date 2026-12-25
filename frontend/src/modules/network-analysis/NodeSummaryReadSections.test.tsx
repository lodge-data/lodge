// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { beforeEach, afterEach, expect, it, vi } from "vitest";
import { NodeSummaryPopover } from "./NodeSummaryPopover";
import { forgetEntityReads } from "./entityReadCache";
import type { GraphNode } from "./types";
const api = vi.hoisted(() => ({apiFetch: vi.fn()}));
vi.mock("@/api/client", () => api);
const id = "22222222-2222-4222-8222-222222222222";
const project = "11111111-1111-4111-8111-111111111111";
const detail = {
  id, entity_type:"person", canonical_name:"Record", properties:{},
  profile:null, context_summary:"", mention_count:3, source_documents:[],
  relationships:[{id:"r1",entity_id:"33333333-3333-4333-8333-333333333333",entity_name:"Peer",entity_type:"person",relationship_type:"works_with",direction:"outgoing"}],
  relationships_window:{limit:4,returned:1,total:11,has_more:true},
  metrics:{degree:7, pagerank:0, betweenness:0, community:0},
};
const brief = {
  id, entity_type:"person", canonical_name:"Record", as_of:"2026-01-01T00:00:00Z",
  score:null, learned_scores:[], relationships:[], relationships_total:9,
  activity:{active:[],recent_count:0}, signals:[], signal_days:7, timed_types:[],
};
let root: Root, host: HTMLDivElement;
beforeEach(() => {
  forgetEntityReads(); api.apiFetch.mockReset();
  api.apiFetch.mockImplementation(async (path: string) => path.includes("/brief?") ? brief : detail);
  host=document.createElement("div");document.body.append(host);root=createRoot(host);
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
});
afterEach(async () => {
  await act(async () => root.unmount());host.remove();
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:false});
});
async function open(stats: boolean, withBrief: boolean, node?: GraphNode) {
  await act(async () => root.render(<NodeSummaryPopover nodeId={id} projectId={project}
    x={10} y={10} node={node} canOpenDetails={false} onOpenDetails={()=>{}} onClose={()=>{}}
    cardOptions={{default:{stats, ...(withBrief ? {brief:{}} : {})}}} />));
  return api.apiFetch.mock.calls.map(([path]) => path as string);
}
it("opens a brief card with hidden statistics without issuing a full-detail read", async () => {
  const paths=await open(false,true);
  expect(paths).toHaveLength(2);
  expect(paths.some(path=>path.includes("/brief?"))).toBe(true);
  expect(paths.some(path=>path.endsWith("include_relationships=false&include_metrics=false"))).toBe(true);
});
it("uses the brief total for visible statistics without a projection read", async () => {
  const paths=await open(true,true);
  expect(paths).toHaveLength(2);
  expect(host.textContent).toContain("9 connections");
});
it("uses the complete connection window total without projection statistics", async () => {
  const node={id,label:"Record",entity_type:"person",metrics:detail.metrics} as GraphNode;
  const paths=await open(true,false,node);
  expect(paths).toHaveLength(2);
  expect(paths.some(path=>path.endsWith("relationship_limit=4&include_metrics=false"))).toBe(true);
});

it("prefers the current brief total to an older graph statistic", async () => {
  const node={id,label:"Record",entity_type:"person",metrics:detail.metrics} as GraphNode;
  const paths=await open(true,true,node);
  expect(paths).toHaveLength(2);
  expect(host.textContent).toContain("9 connections");
  expect(host.textContent).not.toContain("7 connections");
});
it("uses the connection window total when neither a brief nor graph node exists", async () => {
  const paths=await open(true,false);
  expect(paths).toHaveLength(2);
  expect(paths.some(path=>path.endsWith("relationship_limit=4&include_metrics=false"))).toBe(true);
  expect(host.textContent).toContain("11 connections");
});

it("does not revive an expired brief when its configuration is disabled and enabled again", async () => {
  await open(true,true);
  expect(host.textContent).toContain("9 connections");
  forgetEntityReads();
  await open(true,false);
  let resolveBrief!: (value: typeof brief) => void;
  api.apiFetch.mockImplementation((path: string) => path.includes("/brief?")
    ? new Promise((resolve) => {resolveBrief=resolve;}) : Promise.resolve(detail));
  await open(true,true);
  expect(host.textContent).not.toContain("9 connections");
  expect(host.textContent).not.toContain("11 connections");
  await act(async () => resolveBrief({...brief,relationships_total:17}));
  expect(host.textContent).toContain("17 connections");
});
it("reports an unavailable brief without a projection fallback or invented count", async () => {
  api.apiFetch.mockImplementation(async (path: string) => {
    if(path.includes("/brief?")) throw new Error("Unavailable");
    return detail;
  });
  const paths=await open(true,true);
  expect(paths).toHaveLength(2);
  expect(host.textContent).toContain("Brief unavailable");
  expect(host.textContent).not.toContain("7 connections");
});
