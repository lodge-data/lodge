import { createContext, useContext, useEffect, useRef } from "react";

export interface FooterSaveAction {
  id: string;
  label: string;
  dirty: boolean;
  saving: boolean;
  save: () => void | Promise<void>;
}

interface FooterSavesContextValue {
  actions: FooterSaveAction[];
  register: (action: FooterSaveAction) => void;
  unregister: (id: string) => void;
}

export const FooterSavesContext = createContext<FooterSavesContextValue | null>(
  null,
);

export function useFooterSaveActions(): FooterSaveAction[] {
  return useContext(FooterSavesContext)?.actions ?? [];
}

export function latestFooterSave(
  getAction: () => FooterSaveAction,
): FooterSaveAction["save"] {
  return () => getAction().save();
}

/** Register a save action for the host inspector's footer. Re-registers on
 * every dirty/saving change; unregisters on unmount. Returns true when a
 * provider exists (callers keep an inline button as fallback otherwise). */
export function useRegisterFooterSave(action: FooterSaveAction): boolean {
  const context = useContext(FooterSavesContext);
  const latestAction = useRef(action);
  latestAction.current = action;
  const { id } = action;
  const register = context?.register;
  const unregister = context?.unregister;
  useEffect(() => {
    if (!register || !unregister) return;
    register({
      ...action,
      save: latestFooterSave(() => latestAction.current),
    });
    return () => unregister(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- identity tracked by fields
  }, [register, unregister, id, action.dirty, action.saving, action.label]);
  return Boolean(context);
}
