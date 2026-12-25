import { describe, expect, it, vi } from "vitest";
import { onUniverRendered } from "./univerRenderReady";

function lifecycle(initialStage = 1) {
  let handler: ((event: { stage: number }) => void) | undefined;
  const dispose = vi.fn();
  const facade = {
    getCurrentLifecycleStage: () => initialStage,
    Event: { LifeCycleChanged: "LifeCycleChanged" },
    addEvent: vi.fn((_event: unknown, next: typeof handler) => {
      handler = next;
      return { dispose };
    }),
  };
  return {
    facade: facade as unknown as Parameters<typeof onUniverRendered>[0],
    emit: (stage: number) => handler?.({ stage }),
    dispose,
    addEvent: facade.addEvent,
  };
}

describe("workbook render readiness", () => {
  it("does not expose navigation while the initial sheet rendering can reset the viewport", () => {
    const source = lifecycle();
    const navigate = vi.fn();
    onUniverRendered(source.facade, 2, navigate);
    source.emit(1);
    expect(navigate).not.toHaveBeenCalled();
    source.emit(2);
    expect(navigate).toHaveBeenCalledOnce();
    expect(source.dispose).toHaveBeenCalledOnce();
    source.emit(3);
    expect(navigate).toHaveBeenCalledOnce();
  });

  it.each([2, 3])(
    "immediately enables navigation for an already rendered stage %s",
    (stage) => {
      const source = lifecycle(stage);
      const navigate = vi.fn();
      onUniverRendered(source.facade, 2, navigate);
      expect(navigate).toHaveBeenCalledOnce();
      expect(source.addEvent).not.toHaveBeenCalled();
    },
  );

  it("does not navigate after the workbook has unmounted", () => {
    const source = lifecycle();
    const navigate = vi.fn();
    const cancel = onUniverRendered(source.facade, 2, navigate);
    cancel();
    source.emit(2);
    expect(navigate).not.toHaveBeenCalled();
    expect(source.dispose).toHaveBeenCalledOnce();
  });
});
