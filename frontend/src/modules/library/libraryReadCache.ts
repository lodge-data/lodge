import { subscribeAuthBoundary } from "@/lib/authBoundary";
import type { ChildrenPage, ItemList } from "./api";

type Page = ChildrenPage | ItemList;
const pages = new Map<string, { page: Page; time: number }>();
subscribeAuthBoundary(() => pages.clear());

/** A recent first page paints immediately while its governed read revalidates. */
export function cachedLibraryPage(key: string, now = Date.now()): Page | null {
  const entry = pages.get(key);
  if (!entry || now - entry.time > 5_000) {
    pages.delete(key);
    return null;
  }
  pages.delete(key);
  pages.set(key, entry);
  return entry.page;
}

export function rememberLibraryPage(
  key: string,
  page: Page,
  now = Date.now(),
): void {
  pages.delete(key);
  pages.set(key, { page, time: now });
  if (pages.size > 20) pages.delete(pages.keys().next().value!);
}
