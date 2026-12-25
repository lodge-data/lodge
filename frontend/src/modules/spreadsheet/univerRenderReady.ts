import type { FUniver } from "@univerjs/core/facade";

type LifecycleFacade = Pick<
  FUniver,
  "addEvent" | "Event" | "getCurrentLifecycleStage"
>;

/** Run once after initial rendering, or immediately for an already rendered workbook. */
export function onUniverRendered(
  facade: LifecycleFacade,
  renderedStage: number,
  ready: () => void,
): () => void {
  if (facade.getCurrentLifecycleStage() >= renderedStage) {
    ready();
    return () => {};
  }
  let finished = false;
  const listener = facade.addEvent(facade.Event.LifeCycleChanged, ({ stage }) => {
    if (finished || stage < renderedStage) return;
    finished = true;
    listener.dispose();
    ready();
  });
  return () => {
    if (finished) return;
    finished = true;
    listener.dispose();
  };
}
