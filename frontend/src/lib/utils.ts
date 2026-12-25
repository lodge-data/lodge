import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";
import { getActiveLocale } from "@/lib/i18n";

/**
 * tailwind-merge only knows Tailwind's default font sizes. Without this, the
 * named sizes in index.css (`text-meta`, `text-caption`, ...) read as text
 * colors and a later `text-primary` silently drops them.
 */
const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      text: ["title", "heading", "body", "meta", "label", "caption"],
    },
  },
});

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatDateTime(iso: string | null, fallback = "—"): string {
  if (!iso) return fallback;
  return new Date(iso).toLocaleString(getActiveLocale());
}

/** Canonical focus-visible ring for bare ``<input>``/``<select>``
 * controls. Matches the ring shape on
 * ``components/ui/input.tsx`` (3px ring at 50% opacity) so all
 * keyboard-focused form controls look the same. */
export const FOCUS_VISIBLE_RING =
  "focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50";

/** Focus-within variant for inputs nested inside a styled
 * container — the parent gets the ring, not the bare input. */
export const FOCUS_WITHIN_RING =
  "focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring/50";
