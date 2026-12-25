import { useEffect, useEffectEvent } from "react";

/** Snapshot defaults when editing starts. Refreshed props must not erase edits. */
export function useEditorSession(
  open: boolean,
  identity: string,
  initialize: () => void | (() => void),
) {
  const start = useEffectEvent(initialize);
  useEffect(() => {
    if (open) return start();
  }, [open, identity]);
}
