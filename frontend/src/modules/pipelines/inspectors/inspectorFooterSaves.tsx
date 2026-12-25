import { useCallback, useMemo, useState, type ReactNode } from "react";

import {
  FooterSavesContext,
  useRegisterFooterSave,
  type FooterSaveAction,
} from "./inspectorFooterSaveContext";

export function FooterSavesProvider({ children }: { children: ReactNode }) {
  const [actions, setActions] = useState<FooterSaveAction[]>([]);
  const register = useCallback((action: FooterSaveAction) => {
    setActions((current) => [
      ...current.filter((existing) => existing.id !== action.id),
      action,
    ]);
  }, []);
  const unregister = useCallback((id: string) => {
    setActions((current) => current.filter((existing) => existing.id !== id));
  }, []);
  const value = useMemo(
    () => ({ actions, register, unregister }),
    [actions, register, unregister],
  );
  return (
    <FooterSavesContext.Provider value={value}>
      {children}
    </FooterSavesContext.Provider>
  );
}

/**
 * Puts a save in the step modal's footer. Hosts that own their save state
 * above the modal render this inside it; sections call
 * `useRegisterFooterSave` directly.
 */
export function FooterSave(action: FooterSaveAction) {
  useRegisterFooterSave(action);
  return null;
}
