import { createContext, useContext } from "react";
import type { ValueMenuRequest } from "./valueMenuRequest";

/** Opens the value menu at viewport coordinates of this document. */
export type OpenValueMenu = (
  request: ValueMenuRequest,
  options?: { projectId?: string | null },
) => void;

/** A surface whose menu lives elsewhere (an embedded frame forwarding to
 *  its host) provides its own opener here. */
export const ValueMenuContext = createContext<OpenValueMenu | null>(null);

/** The document's value menu opener; null where no host shows one. */
export function useValueMenu(): OpenValueMenu | null {
  return useContext(ValueMenuContext);
}
