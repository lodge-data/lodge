/**
 * One app on the Apps page, as a card or as a row. All of it opens the app,
 * apart from the star.
 *
 * The thumbnail is the app's latest screenshot when the directory gives one
 * (only to members of the app's project: captures are rendered as an
 * administrator and may show records others cannot read). Anyone else, and an
 * app not captured yet, gets the app's cover: its logo, or its initial, on a
 * color of its own.
 */

import { useState, type MouseEvent } from "react";
import { IconLoader2, IconStar, IconStarFilled } from "@tabler/icons-react";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { formatDateTime, formatRelativeTime, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type { AppsPageApp } from "@/modules/apps-page/appsPageData";

interface AppItemProps {
  app: AppsPageApp;
  /** Whether to say which organization and project the app belongs to. */
  showOrganization: boolean;
  showPlace: boolean;
  opening: boolean;
  failed: boolean;
  onOpen: () => void;
  onStar: () => void;
}

/** Stretches the app's link over its whole card or row, under the star. */
const COVERING_LINK =
  "after:absolute after:inset-0 after:content-[''] focus-visible:outline-none focus-visible:after:rounded-lg focus-visible:after:ring-2 focus-visible:after:ring-ring focus-visible:after:ring-offset-2 focus-visible:after:ring-offset-background";

function AppLink({ app, opening, onOpen }: Pick<AppItemProps, "app" | "opening" | "onOpen">) {
  return (
    <a
      href={app.href}
      onClick={(event: MouseEvent) => {
        // A guest's app needs its own session first; a member's opens as is.
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
        event.preventDefault();
        onOpen();
      }}
      aria-busy={opening}
      // The card and the row shorten the description; pointing at either shows all of it.
      title={app.description ?? undefined}
      className={COVERING_LINK}
    >
      {app.name}
    </a>
  );
}

function StarButton({ app, onStar }: Pick<AppItemProps, "app" | "onStar">) {
  const { t: i18nT } = useI18n();
  if (app.starred === null) return null;
  const Star = app.starred ? IconStarFilled : IconStar;
  const label = app.starred ? i18nT("Remove star") : i18nT("Star");
  return (
    <LightweightTooltip label={label} className="z-10 shrink-0">
      <button
        type="button"
        aria-label={i18nT("Star {name}", { name: app.name })}
        aria-pressed={app.starred}
        onClick={onStar}
        className={cn(
          "grid size-7 place-items-center rounded-full transition hover:bg-surface-hover focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          app.starred
            ? "text-amber-500"
            : "text-muted-foreground group-hover:opacity-100 [@media(hover:hover)]:opacity-0",
        )}
      >
        <Star className="size-4" aria-hidden="true" />
      </button>
    </LightweightTooltip>
  );
}

function Updated({ at }: { at: string }) {
  const { locale } = useI18n();
  return (
    <time dateTime={at} title={formatDateTime(at, locale)}>
      {formatRelativeTime(at, locale)}
    </time>
  );
}

/** The app's organization and project, unless its name already says so. */
function placeOf({
  app,
  showOrganization,
  showPlace,
}: Pick<AppItemProps, "app" | "showOrganization" | "showPlace">): string {
  const same = app.place?.trim().toLowerCase() === app.name.trim().toLowerCase();
  return [showOrganization ? app.organization : null, showPlace && !same ? app.place : null]
    .filter(Boolean)
    .join(" / ");
}

function OpenFailed() {
  const { t: i18nT } = useI18n();
  return (
    <p className="text-xs text-destructive" role="alert">
      {i18nT("This app could not be opened. Sign in again from the app.")}
    </p>
  );
}

export function AppTile(props: AppItemProps) {
  const { app, opening, failed, onOpen, onStar } = props;
  const place = placeOf(props);
  return (
    <li className="group relative flex min-w-0 flex-col gap-2.5">
      <div className="relative aspect-[16/10] w-full overflow-hidden rounded-lg border border-border transition group-hover:border-foreground/30 group-hover:shadow-md">
        <Thumbnail app={app} />
        {opening ? <Opening /> : null}
      </div>
      <div className="flex min-w-0 flex-col gap-0.5">
        <div className="flex min-h-7 items-center gap-1">
          <p className="min-w-0 flex-1 break-words text-body font-medium text-foreground">
            <AppLink app={app} opening={opening} onOpen={onOpen} />
          </p>
          <StarButton app={app} onStar={onStar} />
        </div>
        {app.description ? (
          <p className="line-clamp-2 break-words text-label text-muted-foreground">
            {app.description}
          </p>
        ) : null}
        {place || app.updatedAt ? (
          <p className="flex min-w-0 gap-1.5 pt-0.5 text-caption text-muted-foreground/80">
            {place ? (
              <span className="min-w-0 break-words">{place}</span>
            ) : null}
            {place && app.updatedAt ? <span aria-hidden="true">·</span> : null}
            {app.updatedAt ? (
              <span className="shrink-0">
                <Updated at={app.updatedAt} />
              </span>
            ) : null}
          </p>
        ) : null}
        {failed ? <OpenFailed /> : null}
      </div>
    </li>
  );
}

export function AppRow(props: AppItemProps) {
  const { app, opening, failed, onOpen, onStar } = props;
  const place = placeOf(props);
  return (
    <li className="group relative flex min-w-0 items-center gap-3 px-1 py-2 hover:bg-surface-hover">
      <div className="relative aspect-[16/10] w-16 shrink-0 overflow-hidden rounded border border-border">
        <Thumbnail app={app} small />
        {opening ? <Opening /> : null}
      </div>
      <div className="min-w-0 flex-1">
        <p className="break-words text-body font-medium text-foreground">
          <AppLink app={app} opening={opening} onOpen={onOpen} />
        </p>
        {app.description ? (
          <p className="truncate text-label text-muted-foreground">{app.description}</p>
        ) : null}
        {failed ? <OpenFailed /> : null}
      </div>
      {place ? (
        <span className="hidden w-52 break-words text-label text-muted-foreground md:block">
          {place}
        </span>
      ) : null}
      {app.updatedAt ? (
        <span className="hidden w-28 text-right text-label text-muted-foreground sm:block">
          <Updated at={app.updatedAt} />
        </span>
      ) : null}
      <StarButton app={app} onStar={onStar} />
    </li>
  );
}

function Opening() {
  return (
    <span className="absolute inset-0 flex items-center justify-center bg-background/60">
      <IconLoader2 className="size-5 animate-spin text-foreground" aria-hidden="true" />
    </span>
  );
}

function Thumbnail({ app, small = false }: { app: AppsPageApp; small?: boolean }) {
  const [failed, setFailed] = useState(false);
  if (app.thumbnail && !failed) {
    return (
      <img
        src={app.thumbnail}
        alt=""
        loading="lazy"
        onError={() => setFailed(true)}
        className="size-full bg-background object-cover object-left-top"
        draggable={false}
      />
    );
  }
  return <Cover app={app} small={small} />;
}

/** A hue of the app's own, the same on every visit. */
function hueOf(name: string): number {
  let hash = 0;
  for (const character of name) hash = (hash * 31 + (character.codePointAt(0) ?? 0)) % 360;
  return hash;
}

function Cover({ app, small }: { app: AppsPageApp; small: boolean }) {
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
      <span className={cn(
          "flex items-center justify-center bg-white/85 shadow-sm ring-1 ring-black/5",
          small ? "size-6 rounded-md" : "size-14 rounded-2xl",
        )}>
        {app.logo ? (
          <img src={app.logo} alt="" className="max-h-[62%] max-w-[62%] object-contain" draggable={false} />
        ) : (
          <span
            className={cn("font-semibold", small ? "text-label" : "text-2xl")}
            style={{ color: `oklch(0.42 0.12 ${hue})` }}
          >
            {initial}
          </span>
        )}
      </span>
    </div>
  );
}
