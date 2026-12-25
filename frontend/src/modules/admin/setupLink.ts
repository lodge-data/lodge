import { useCallback } from "react";
import { toast } from "sonner";
import { useI18n } from "@/lib/i18n";

/** Absolute URL for a password setup path the server returned. */
export function setupLinkUrl(path: string): string {
  return new URL(path, window.location.origin).toString();
}

/** Copy a setup link, falling back to showing it in a toast when the
 * clipboard is unavailable so the admin can still hand it over. */
export function useCopySetupLink(): (url: string) => Promise<void> {
  const { t: i18nT } = useI18n();
  return useCallback(
    async (url: string) => {
      try {
        await navigator.clipboard.writeText(url);
        toast.success(i18nT("Password setup link copied"));
      } catch {
        toast.message(i18nT("Password setup link ready"), { description: url });
      }
    },
    [i18nT],
  );
}
