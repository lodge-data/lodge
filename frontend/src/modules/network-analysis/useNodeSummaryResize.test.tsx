// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { describe, expect, it } from "vitest";
import { boundedSummarySize, useNodeSummaryResize } from "./useNodeSummaryResize";
import { NodeSummaryResizeHandle } from "./NodeSummaryResizeHandle";
import { useRef } from "react";

describe("summary card resizing", () => {
  it("keeps a usable minimum within narrow panes", () => {
    expect(boundedSummarySize({width: 50, height: 40}, {width: 700, height: 600})).toEqual({width:240,height:160});
    expect(boundedSummarySize({width: 900, height: 800}, {width: 200, height: 120})).toEqual({width:200,height:120});
  });

  it("resizes with the arrow keys and keeps the focused control accessible", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const root = createRoot(host);
    Object.assign(globalThis, {IS_REACT_ACT_ENVIRONMENT: true});
    function Fixture() {
      const ref = useRef<HTMLDivElement>(null);
      const resize = useNodeSummaryResize(ref, null);
      return <div ref={ref} style={resize.size}><NodeSummaryResizeHandle handleProps={resize.handleProps}/></div>;
    }
    try {
      await act(async () => root.render(<Fixture/>));
      const card = host.firstElementChild as HTMLElement;
      card.getBoundingClientRect = () => ({left:20,top:20,width:400,height:300,right:420,bottom:320,x:20,y:20,toJSON(){}});
      const handle = host.querySelector("button")!;
      expect(handle.getAttribute("aria-label")).toContain("Resize card");
      await act(async () => handle.dispatchEvent(new KeyboardEvent("keydown", {key:"ArrowRight",bubbles:true})));
      expect(card.style.width).toBe("416px");
      expect(card.style.height).toBe("300px");
      await act(async () => handle.dispatchEvent(new KeyboardEvent("keydown", {key:"ArrowDown",shiftKey:true,bubbles:true})));
      expect(card.style.height).toBe("364px");
    } finally {
      await act(async () => root.unmount());host.remove();
      Object.assign(globalThis, {IS_REACT_ACT_ENVIRONMENT:false});
    }
  });
});
