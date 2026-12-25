import { subscribeAuthBoundary } from "@/lib/authBoundary";
import type { LibraryItem } from "./types";

export interface LibraryClipboard {
  projectId: string;
  items: LibraryItem[];
  cut: boolean;
}

let value: LibraryClipboard | null = null;
const listeners = new Set<() => void>();
export const readLibraryClipboard = () => value;
export function writeLibraryClipboard(next: LibraryClipboard | null) {
  value = next;
  for (const listener of listeners) listener();
}
export function subscribeLibraryClipboard(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
subscribeAuthBoundary(() => writeLibraryClipboard(null));
