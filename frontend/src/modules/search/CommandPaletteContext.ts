import { createContext, useContext } from "react";
import { defineSourceText } from "@/lib/i18n";


export interface CommandPaletteContextValue {
  open: () => void;
  close: () => void;
  isOpen: boolean;
}

export const CommandPaletteContext =
  createContext<CommandPaletteContextValue | null>(null);

export function useCommandPalette(): CommandPaletteContextValue {
  const ctx = useContext(CommandPaletteContext);
  if (!ctx) {
    throw new Error(
      defineSourceText("useCommandPalette must be used inside CommandPaletteProvider"),
    );
  }
  return ctx;
}
