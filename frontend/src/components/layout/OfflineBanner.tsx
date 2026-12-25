import { useOnlineStatus } from "@/hooks/useOnlineStatus";
import { ShellCloudOffIcon } from "./ShellIcons";
import { useI18n } from "@/lib/i18n";

/** Sticky top banner shown while ``navigator.onLine`` is false.
 * The service worker (N12) keeps recently-viewed documents,
 * datasets, embeds, and publications readable offline; this
 * banner explains why the user can navigate but can't save and
 * reminds them their reads may be cached snapshots. */
export function OfflineBanner() {
  const { t: i18nT } = useI18n();
  const online = useOnlineStatus();
  if (online) return null;
  return (
    <div
      role="status"
      aria-live="polite"
      className="fixed inset-x-0 top-0 z-[60] flex items-center justify-center gap-2 border-b border-amber-500/30 bg-amber-500/95 px-3 py-1.5 text-xs text-amber-950 shadow-sm dark:bg-amber-600/95 dark:text-amber-50"
    >
      <ShellCloudOffIcon className="h-3.5 w-3.5" />
      <span>
        {i18nT(
          "You're offline. Reads use the most recent cached snapshot; saves and other changes are paused until the network returns.",
        )}
      </span>
    </div>
  );
}
