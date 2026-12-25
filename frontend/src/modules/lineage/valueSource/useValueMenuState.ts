import { useCallback, useState } from "react";
import { parseValueMenuRequest, type ValueMenuRequest } from "./valueMenuRequest";
import type { OpenValueMenu } from "./valueMenuContext";

export interface OpenedValueMenu {
  request: ValueMenuRequest;
  projectId: string | null;
  /** A fresh key per opening, so a new request remounts the menu. */
  key: number;
}

/**
 * The value menu a document shows, and its opener. One check for every
 * opener (app frames, Lodge's own tags, graph nodes): only UUID references
 * with readable property names reach the reads the menu makes as the viewer.
 */
export function useValueMenuState() {
  const [opened, setOpened] = useState<OpenedValueMenu | null>(null);
  const open = useCallback<OpenValueMenu>((request, options) => {
    const parsed = parseValueMenuRequest(request);
    if (!parsed.ok) {
      console.warn("Value menu request refused", parsed.reason);
      return;
    }
    setOpened((current) => ({
      request: parsed.request,
      projectId: options?.projectId ?? null,
      key: (current?.key ?? 0) + 1,
    }));
  }, []);
  const close = useCallback(() => setOpened(null), []);
  return { opened, open, close };
}
