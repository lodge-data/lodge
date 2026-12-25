import { createContext, useContext, useEffect } from "react";
export const AssetTabContext = createContext<((title: string) => void) | null>(
  null,
);
export function useAssetTabTitle(title: string) {
  const setTitle = useContext(AssetTabContext);
  useEffect(() => {
    if (title) setTitle?.(title);
  }, [setTitle, title]);
}
