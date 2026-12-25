/**
 * One app on the Apps page: a full thumbnail, then its name, what it is for
 * and where it sits. The whole card opens the app.
 *
 * The thumbnail is the app's latest screenshot when the directory gives one
 * (only to members of the app's project: captures are rendered as an
 * administrator and may show records others cannot read). Anyone else, and an
 * app not captured yet, gets the app's cover: its logo, or its initial, on a
 * color of its own.
 */

import { useState } from "react";
import { IconLoader2 } from "@tabler/icons-react";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type { AppsPageApp } from "@/modules/apps-page/appsPageData";

export function AppTile({
  app,
  opening,
  failed,
  onOpen,
}: {
  app: AppsPageApp;
  opening: boolean;
  failed: boolean;
  onOpen: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <a
      href={app.href}
      onClick={(event) => {
        // A guest's app needs its own session first; a member's opens as is.
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
        event.preventDefault();
        onOpen();
      }}
      aria-busy={opening}
      className={cn(
        "group flex h-full flex-col overflow-hidden rounded-xl border border-border bg-card text-left transition",
        "hover:border-foreground/25 hover:shadow-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
      )}
    >
      <div className="relative aspect-[16/10] w-full overflow-hidden border-b border-border">
        <Thumbnail app={app} />
        {opening ? (
          <span className="absolute inset-0 flex items-center justify-center bg-background/60">
            <IconLoader2 className="size-5 animate-spin text-foreground" aria-hidden="true" />
          </span>
        ) : null}
      </div>
      <div className="flex flex-1 flex-col gap-1 p-3">
        <p className="break-words text-sm font-medium leading-snug text-foreground">{app.name}</p>
        {app.description ? (
          <p className="break-words text-xs leading-relaxed text-muted-foreground">
            {app.description}
          </p>
        ) : null}
        {app.place ? (
          <p className="mt-auto break-words pt-1 text-[11px] uppercase tracking-wide text-muted-foreground/80">
            {app.place}
          </p>
        ) : null}
        {failed ? (
          <p className="text-xs text-destructive" role="alert">
            {i18nT("This app could not be opened. Sign in again from the app.")}
          </p>
        ) : null}
      </div>
    </a>
  );
}

function Thumbnail({ app }: { app: AppsPageApp }) {
  const [failed, setFailed] = useState(false);
  if (app.thumbnail && !failed) {
    return (
      <img
        src={app.thumbnail}
        alt=""
        loading="lazy"
        onError={() => setFailed(true)}
        className="size-full bg-background object-cover object-top transition-transform duration-300 group-hover:scale-[1.02]"
        draggable={false}
      />
    );
  }
  return <Cover app={app} />;
}

/** A hue of the app's own, the same on every visit. */
function hueOf(name: string): number {
  let hash = 0;
  for (const character of name) hash = (hash * 31 + (character.codePointAt(0) ?? 0)) % 360;
  return hash;
}

function Cover({ app }: { app: AppsPageApp }) {
  const hue = hueOf(app.name);
  const initial = Array.from(app.name.trim())[0]?.toUpperCase() ?? "?";
  return (
    <div
      aria-hidden="true"
      className="flex size-full items-center justify-center"
      style={{
        background: `linear-gradient(135deg, oklch(0.95 0.035 ${hue}), oklch(0.86 0.07 ${(hue + 40) % 360}))`,
      }}
    >
      <span className="flex size-16 items-center justify-center rounded-2xl bg-white/85 shadow-sm ring-1 ring-black/5">
        {app.logo ? (
          <img src={app.logo} alt="" className="max-h-10 max-w-10 object-contain" draggable={false} />
        ) : (
          <span
            className="text-2xl font-semibold"
            style={{ color: `oklch(0.42 0.12 ${hue})` }}
          >
            {initial}
          </span>
        )}
      </span>
    </div>
  );
}
