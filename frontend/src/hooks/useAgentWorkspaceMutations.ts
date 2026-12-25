import { useEffect } from "react";
import { useLatest } from "@/hooks/useLatest";
import { AGENT_WORKSPACE_MUTATION_EVENT } from "./researchStreamPump";

/** Debounce between agent mutations and the pane refresh they trigger: a
 *  burst of tool calls (an agent building several objects back-to-back)
 *  coalesces into one reload instead of hammering the API per call. */
const REFRESH_DEBOUNCE_MS = 1200;

/**
 * Invoke ``onMutation`` (debounced) whenever the research agent completes a
 * workspace-mutating tool call in this browser session. Workspace panes use
 * this to refetch, so the operator watches objects/actions appear as the
 * agent creates them instead of staring at a stale pane.
 *
 * The signal is a window event dispatched by the SSE pump
 * (`researchStreamPump`), so it works for any pane rendered alongside the
 * chat without new plumbing through the component tree.
 */
export function useAgentWorkspaceMutations(onMutation: () => void): void {
  const callbackRef = useLatest(onMutation);

  useEffect(() => {
    let timer: number | null = null;
    const handle = () => {
      if (timer != null) window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        timer = null;
        callbackRef.current();
      }, REFRESH_DEBOUNCE_MS);
    };
    window.addEventListener(AGENT_WORKSPACE_MUTATION_EVENT, handle);
    return () => {
      window.removeEventListener(AGENT_WORKSPACE_MUTATION_EVENT, handle);
      if (timer != null) window.clearTimeout(timer);
    };
  }, [callbackRef]);
}
