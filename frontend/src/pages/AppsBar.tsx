/**
 * The thin bar above an app opened by a signed-in person: back to their Apps
 * page, the app's name, and who is signed in.
 *
 * Shown on a hosted app's page for a guest or a member reading as themselves,
 * and on a project app's runner. Never inside a frame: an app embedded in
 * another site is that site's page, not the person's Apps.
 */

import { useEffect, useState } from "react";
import { IconChevronLeft } from "@tabler/icons-react";
import { BASE_URL } from "@/api/client";
import { useI18n } from "@/lib/i18n";
import { loadGuestApps } from "@/modules/apps-page/appsPageData";

/** Who is signed in: a guest's session on this app, or the member's Lodge session. */
export type AppsBarViewer =
  | { kind: "guest"; link: string; session: string }
  /** `name` when the page already knows it (the runner, inside the signed-in app). */
  | { kind: "member"; name?: string };

async function memberName(): Promise<string | null> {
  const response = await fetch(`${BASE_URL}/auth/me`, {
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  });
  if (!response.ok) return null;
  const body = (await response.json()) as { display_name?: unknown; email?: unknown };
  return typeof body.display_name === "string" && body.display_name
    ? body.display_name
    : typeof body.email === "string"
      ? body.email
      : null;
}

async function viewerName(viewer: AppsBarViewer): Promise<string | null> {
  if (viewer.kind === "member") return memberName();
  const section = await loadGuestApps(viewer.link, viewer.session);
  return section?.person.name ?? null;
}

export function AppsBar({ appName, viewer }: { appName: string; viewer: AppsBarViewer }) {
  const { t: i18nT } = useI18n();
  const known = viewer.kind === "member" ? (viewer.name ?? null) : null;
  const [name, setName] = useState<string | null>(known);
  const link = viewer.kind === "guest" ? viewer.link : null;
  const session = viewer.kind === "guest" ? viewer.session : null;

  useEffect(() => {
    if (known !== null) return;
    let active = true;
    // The name is a courtesy: the bar works without it.
    viewerName(link && session ? { kind: "guest", link, session } : { kind: "member" })
      .then((found) => {
        if (active) setName(found);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [known, link, session]);

  if (window.parent !== window) return null;
  return (
    <nav
      aria-label={i18nT("Apps")}
      className="flex h-10 shrink-0 items-center gap-2 border-b border-border bg-background px-2 text-sm sm:px-3"
    >
      <a
        href="/apps"
        className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring"
      >
        <IconChevronLeft className="size-4" aria-hidden="true" />
        {i18nT("Apps")}
      </a>
      <span className="h-4 w-px bg-border" aria-hidden="true" />
      <span className="min-w-0 flex-1 break-words font-medium leading-tight">{appName}</span>
      {name ? (
        <span className="hidden text-xs text-muted-foreground sm:inline">{name}</span>
      ) : null}
    </nav>
  );
}
