import { useEffect, useState } from "react";

/** Track ``navigator.onLine`` and the browser's ``online`` /
 * ``offline`` events so UI can show "you're offline, viewing a
 * cached snapshot" banners and disable mutation controls. SSR-safe
 * — returns ``true`` (assume online) when ``navigator`` is
 * unavailable, then re-evaluates on mount. */
export function useOnlineStatus(): boolean {
  const [online, setOnline] = useState<boolean>(() => {
    if (typeof navigator === "undefined") return true;
    return navigator.onLine;
  });

  useEffect(() => {
    if (typeof window === "undefined") return;
    const handleOnline = () => setOnline(true);
    const handleOffline = () => setOnline(false);
    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);
    return () => {
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
    };
  }, []);

  return online;
}
