import { useDefaultLayout } from "react-resizable-panels";

export function usePanelLayout(id: string) {
  return useDefaultLayout({ id, storage: localStorage });
}
