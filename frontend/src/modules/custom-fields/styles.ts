import { cn } from "@/lib/utils";

/** Shared className for raw <select> elements in the custom-fields UI.
 *
 * Matches the Input component's visual signature (border-input + focus
 * ring) so the admin dialog and the per-asset editor stay consistent
 * without a per-site copy. */
export const nativeSelectCls = cn(
  "bg-background border-input text-foreground rounded-md border px-3 py-2 text-sm w-full",
  "focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]",
);
