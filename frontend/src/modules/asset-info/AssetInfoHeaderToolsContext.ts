import { createContext, useContext } from "react";

export const AssetInfoHeaderToolsContext =
  createContext<HTMLElement | null>(null);

export function useAssetInfoHeaderToolsTarget(): HTMLElement | null {
  return useContext(AssetInfoHeaderToolsContext);
}
