import type { AppIdeSession } from "./types";
import { safeIdeLaunchUrl } from "./appIdeModel";
import { useI18n } from "@/lib/i18n";

export function AppIdeFrame({
  appName,
  session,
  colorScheme,
  onLoad,
  onError,
}: {
  appName: string;
  session: AppIdeSession;
  colorScheme: "light" | "dark";
  onLoad: () => void;
  onError: () => void;
}) {
  const { t: i18nT } = useI18n();
  const parentOrigin =
    typeof window === "undefined" ? undefined : window.location.origin;
  const launchUrl = safeIdeLaunchUrl(session.launch_url, parentOrigin);
  if (!launchUrl) {
    return (
      <div
        className="flex h-full items-center justify-center px-6 text-sm text-destructive"
        role="alert"
      >
        {i18nT("The app editor returned an invalid launch address.")}
      </div>
    );
  }
  return (
    <iframe
      key={session.id}
      src={launchUrl}
      title={i18nT("{value0} editor", { value0: appName })}
      className="h-full w-full border-0 bg-background"
      style={{ colorScheme }}
      sandbox="allow-same-origin allow-scripts"
      allow="clipboard-read; clipboard-write"
      referrerPolicy="no-referrer"
      onLoad={onLoad}
      onError={onError}
    />
  );
}
