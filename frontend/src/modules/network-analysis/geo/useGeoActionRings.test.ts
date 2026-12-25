// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";
import { publishAuthBoundary } from "@/lib/authBoundary";
import type { PackedNetworkBinaryGraph } from "../network-binary-format";
const api = vi.hoisted(() => ({apiFetch:vi.fn()}));
vi.mock("@/api/client", () => api);

import type { GeoScene } from "./geoScene";
import {
  buildGeoActionRingPoints,
  mergeCheckedActionableIds,
  useGeoActionableEntityIds,
} from "./useGeoActionRings";

describe("buildGeoActionRingPoints", () => {
  it("uses the attached entity position and preserves its elevation transform class", () => {
    const ids = ["known", "unknown"];
    const scene = {
      nodePositions: new Float64Array([
        -87.9, 43.0, 188,
        -87.8, 43.1, 0,
      ]),
      nodeElevationKnown: new Uint8Array([1, 0]),
      nodeRadii: new Float32Array([5, 5]),
      nodeMarkRadii: new Float32Array([5, 5]),
      getNodeIndexById: (id: string) => {
        const index = ids.indexOf(id);
        return index < 0 ? undefined : index;
      },
    } as GeoScene;

    const result = buildGeoActionRingPoints(
      scene,
      new Set(["known", "unknown", "off-map"]),
      true,
      new Set(),
      new Set(),
    );

    expect(result.known).toEqual([
      {
        elevationKnown: true,
        entityId: "known",
        position: [-87.9, 43, 188],
      },
    ]);
    expect(result.unknown).toEqual([
      {
        elevationKnown: false,
        entityId: "unknown",
        position: [-87.8, 43.1, 0],
      },
    ]);
  });

  it("keeps rings only on drawn singletons, respecting hidden and suppressed marks", () => {
    const ids = ["clustered", "singleton", "hidden", "filtered", "dot"];
    const scene = {
      nodePositions: new Float64Array(ids.flatMap((_, index) => [index, index, 0])),
      nodeElevationKnown: new Uint8Array(ids.length),
      nodeRadii: new Float32Array([5, 5, 0, 5, 5]),
      nodeMarkRadii: new Float32Array([0, 0, 0, 5, 5]),
      getNodeIndexById: (id: string) => {
        const index = ids.indexOf(id);
        return index < 0 ? undefined : index;
      },
    } as GeoScene;
    const idsWithActions = new Set(ids);
    const singletonIndices = new Set([1, 2]);
    const suppressed = new Set(["filtered"]);
    const points = buildGeoActionRingPoints(
      scene, idsWithActions, true, singletonIndices, suppressed,
    );
    expect(points.unknown.map((point) => point.entityId)).toEqual(["singleton", "dot"]);
    const clusters = buildGeoActionRingPoints(
      scene, idsWithActions, false, singletonIndices, suppressed,
    );
    expect(clusters.unknown.map((point) => point.entityId)).toEqual(["singleton"]);
    expect(buildGeoActionRingPoints(scene, idsWithActions, false, new Set(), suppressed))
      .toEqual({ known: [], unknown: [] });
  });
});

describe("mergeCheckedActionableIds", () => {
  it("keeps action targets discovered by an overlapping projection request", () => {
    const fromViewport = mergeCheckedActionableIds(new Set(), ["visible"], []);
    const fromFullProjection = mergeCheckedActionableIds(
      fromViewport,
      ["visible", "plan"],
      ["plan"],
    );
    const lateViewport = mergeCheckedActionableIds(
      fromFullProjection,
      ["visible"],
      [],
    );

    expect([...lateViewport]).toEqual(["plan"]);
  });
});

describe("governed map action reads", () => {
  const project="11111111-1111-4111-8111-111111111111";
  const id=(index:number)=>`22222222-2222-4222-8222-${index.toString(16).padStart(12,"0")}`;
  const graph=(ids:string[])=>({nodeCount:ids.length,nodeIdAt:(index:number)=>ids[index]}) as unknown as PackedNetworkBinaryGraph;
  let root:Root,host:HTMLDivElement,result:ReturnType<typeof useGeoActionableEntityIds>;
  let errors:ReturnType<typeof vi.spyOn>;
  function Probe({value,live=true}:{value:PackedNetworkBinaryGraph;live?:boolean}) {
    result=useGeoActionableEntityIds({projectId:project,graph:value,live,refreshToken:0});return null;
  }
  beforeEach(()=>{
    vi.useFakeTimers();api.apiFetch.mockReset();publishAuthBoundary(true);
    Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
    host=document.createElement("div");document.body.append(host);root=createRoot(host);
    errors=vi.spyOn(console,"error").mockImplementation(()=>{});
  });
  afterEach(async()=>{
    await act(async()=>root.unmount());host.remove();errors.mockRestore();vi.useRealTimers();
    Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:false});
  });
  const answer=(ids:string[])=>({actionable_entity_ids:ids,action_target_entity_ids:Object.fromEntries(ids.map(value=>[value,value]))});
  it("batches every visible ID below the app body limit without repeated settled reads", async()=>{
    const ids=Array.from({length:50_001},(_,index)=>id(index));
    const checked:string[]=[];let active=0,maximum=0;
    api.apiFetch.mockImplementation(async(path:string,init:RequestInit)=>{
      expect(path).toBe("/network/geo/object-states?actions_only=true");
      const body=String(init.body);
      if(new TextEncoder().encode(body).byteLength>128*1024) throw new Error("Request body too large");
      const payload=JSON.parse(body);expect(payload.project_id).toBe(project);checked.push(...payload.entity_ids);
      active+=1;maximum=Math.max(maximum,active);
      try {
        await new Promise<void>((resolve,reject)=>{
          const onAbort=()=>{clearTimeout(timer);reject(new DOMException("Cancelled","AbortError"));};
          const timer=setTimeout(()=>{init.signal?.removeEventListener("abort",onAbort);resolve();},10);
          init.signal?.addEventListener("abort",onAbort,{once:true});
        });
        return answer(payload.entity_ids);
      } finally {active-=1;}
    });
    await act(async()=>root.render(createElement(Probe, {value: graph(ids)})));
    await act(async()=>vi.runAllTimersAsync());
    expect(result.entityIds.size).toBe(ids.length);
    expect(result.targetEntityIds.size).toBe(ids.length);
    expect(checked.length).toBe(ids.length);
    const checkedIds=new Set(checked);expect(ids.every(value=>checkedIds.has(value))).toBe(true);
    expect(maximum).toBeLessThanOrEqual(2);expect(api.apiFetch.mock.calls.length).toBeGreaterThan(1);
    expect(errors).not.toHaveBeenCalled();
  });
  it("stops a 50,000-object scan when both initial replies prove no project actions", async()=>{
    api.apiFetch.mockResolvedValue({...answer([]),project_actions_unavailable:true});
    await act(async()=>root.render(createElement(Probe,{value:graph(Array.from({length:50_000},(_,index)=>id(index)))})));
    expect(api.apiFetch).toHaveBeenCalledTimes(2);
    expect(result.entityIds.size).toBe(0);
    expect(errors).not.toHaveBeenCalled();
  });
  it.each([false,true])("continues every batch when one reply lacks a consistent empty proof (%s)",async(inconsistent)=>{
    const ids=Array.from({length:7000},(_,index)=>id(index));
    const checked:string[]=[];
    api.apiFetch.mockImplementation(async(_path:string,init:RequestInit)=>{
      const batch:string[]=JSON.parse(String(init.body)).entity_ids;checked.push(...batch);
      if(batch[0]===id(0))return {...answer([]),project_actions_unavailable:true};
      return {...answer([batch.at(-1)!]),...(inconsistent?{project_actions_unavailable:true}:{})};
    });
    await act(async()=>root.render(createElement(Probe,{value:graph(ids)})));
    expect(checked).toEqual(ids);
    expect(result.entityIds.has(ids.at(-1)!)).toBe(true);
    expect(errors).not.toHaveBeenCalled();
  });
  it("releases a pending empty-proof worker when its sibling fails",async()=>{
    api.apiFetch.mockResolvedValueOnce({...answer([]),project_actions_unavailable:true})
      .mockRejectedValueOnce(new Error("Unavailable"));
    await act(async()=>root.render(createElement(Probe,{value:graph(Array.from({length:7000},(_,index)=>id(index)))})));
    expect(api.apiFetch).toHaveBeenCalledTimes(2);
    expect(result.entityIds.size).toBe(0);
    expect(api.apiFetch.mock.calls.every(([,init])=>init.signal.aborted)).toBe(true);
    expect(errors).toHaveBeenCalledTimes(1);
  });
  it("stops batching when credentials change without merging old replies", async()=>{
    const pending:Array<(value:unknown)=>void>=[];
    api.apiFetch.mockImplementation(()=>new Promise(resolve=>pending.push(resolve)));
    await act(async()=>root.render(createElement(Probe, {value: graph(Array.from({length:5001},(_,index)=>id(index)))})));
    expect(pending).toHaveLength(2);publishAuthBoundary(false);
    await act(async()=>{for(const finish of pending)finish(answer([id(0)]));});
    expect(api.apiFetch).toHaveBeenCalledTimes(2);expect(result.entityIds.size).toBe(0);
    expect(errors).not.toHaveBeenCalled();
  });
  it("retains a checked target from a full projection that finishes after its viewport", async()=>{
    let finish!:(value:unknown)=>void;
    api.apiFetch.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve;})).mockResolvedValueOnce(answer([])).mockResolvedValue(answer([id(1)]));
    await act(async()=>root.render(createElement(Probe,{value:graph([id(0),id(1)])})));
    await act(async()=>root.render(createElement(Probe,{value:graph([id(0)])})));
    await act(async()=>finish(answer([id(1)])));
    expect(result.entityIds.has(id(1))).toBe(true);
    // The retained target is rechecked alongside the current viewport.
    expect(api.apiFetch.mock.calls.some(([,init])=>JSON.parse(String(init.body)).entity_ids.includes(id(1)))).toBe(true);
    expect(errors).not.toHaveBeenCalled();
  });
  it("hides targets from the previous credential scope while a fresh read is pending", async()=>{
    let finish!:(value:unknown)=>void;
    api.apiFetch.mockResolvedValueOnce(answer([id(0)])).mockImplementation(()=>new Promise(resolve=>{finish=resolve;}));
    const value=graph([id(0)]);
    await act(async()=>root.render(createElement(Probe, {value: value})));
    expect(result.entityIds.has(id(0))).toBe(true);publishAuthBoundary(false);
    await act(async()=>root.render(createElement(Probe, {value: value})));
    expect(result.entityIds.size).toBe(0);
    await act(async()=>finish(answer([])));
    expect(result.entityIds.size).toBe(0);expect(errors).not.toHaveBeenCalled();
  });
  it("keeps the verified answer when a later batch fails and aborts remaining work", async()=>{
    const pending:Array<{resolve:(value:unknown)=>void;reject:(error:Error)=>void;signal?:AbortSignal|null}>=[];
    api.apiFetch.mockResolvedValueOnce(answer([id(0)])).mockImplementation((_path:string,init:RequestInit)=>new Promise((resolve,reject)=>{
      const onAbort=()=>reject(new DOMException("Cancelled","AbortError"));
      init.signal?.addEventListener("abort",onAbort,{once:true});
      pending.push({resolve:(value)=>{init.signal?.removeEventListener("abort",onAbort);resolve(value);},reject,signal:init.signal});
    }));
    await act(async()=>root.render(createElement(Probe, {value: graph([id(0)])})));
    await act(async()=>root.render(createElement(Probe, {value: graph(Array.from({length:7000},(_,index)=>id(index)))})));
    await act(async()=>pending[0].resolve(answer([id(1)])));
    expect(result.entityIds.size).toBe(1);expect(result.entityIds.has(id(0))).toBe(true);
    const calls=api.apiFetch.mock.calls.length;
    await act(async()=>pending[1].reject(new Error("Unavailable")));
    expect(result.entityIds.size).toBe(1);expect(result.entityIds.has(id(1))).toBe(false);
    expect(api.apiFetch).toHaveBeenCalledTimes(calls);expect(pending.every(value=>value.signal?.aborted)).toBe(true);
    expect(errors).toHaveBeenCalledTimes(1);
  });
});
