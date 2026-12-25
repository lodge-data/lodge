/**
 * What the Apps page lists, and how it opens each app.
 *
 * A person reaches the page as a member signed in to Lodge on this host (their
 * session cookie), as a guest holding sessions this browser kept from signing
 * in to their apps, or both. Members read `GET /api/apps`. A guest's list is
 * read with any one of their kept sessions (`.../guest/apps`); every kept
 * session is tried, so one that ended does not hide the rest, and a guest of
 * two organizations sees both. Opening a guest's app first asks for a session
 * of that app's own (`.../guest/open`) and keeps it where the app's page looks.
 */

import { BASE_URL, refreshSession } from "@/api/client";
import { parseAppLogo } from "@/modules/app-workspace/appLogo";
import {
  guestEndpoint,
  isHostedLink,
  keptGuestSessions,
  loadGuestSession,
  parseGuestSession,
  saveGuestSession,
} from "@/modules/app-workspace/publicGuestSignIn";
/** The page's storage: the browser's, which the hosted app page keeps sessions in. */
export interface Keep {
  keep: Pick<Storage, "getItem" | "setItem" | "removeItem" | "key" | "length">;
  now: () => number;
}

export interface AppsPageApp {
  /** Stable within the list. */
  key: string;
  name: string;
  description: string | null;
  logo: string | null;
  /** Where the app sits, for members: its project's name. */
  place: string | null;
  /** The path this host opens it at. */
  href: string;
  /** The app's latest screenshot, given to project members only. */
  thumbnail: string | null;
  /** A guest's app is opened from one of their sessions first. */
  guest: { fromLink: string; session: string; link: string } | null;
}

export interface AppsPageSection {
  key: string;
  /** The organization, or `null` when the member has none. */
  organization: string | null;
  person: { name: string; email: string | null };
  kind: "member" | "guest";
  apps: AppsPageApp[];
}

export interface MemberDirectory {
  section: AppsPageSection;
  /** The person also works in the Lodge platform. */
  platform: boolean;
}

export type MemberLoad =
  | { status: "signed_in"; directory: MemberDirectory }
  | { status: "signed_out" }
  | { status: "failed" };


/** A screenshot URL the directory may hand the page: the app screenshot route only. */
function safeThumbnail(value: unknown): string | null {
  return typeof value === "string" &&
    /^\/api\/workspace-thumbnails\/app\/[0-9a-f-]{36}\?v=\d+$/.test(value)
    ? value
    : null;
}

function text(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function logo(value: unknown): string | null {
  return typeof value === "string" ? (parseAppLogo(value) ?? null) : null;
}

/** A same-origin path the directory may send the browser to; anything else is dropped. */
function safeHref(value: unknown): string | null {
  if (typeof value !== "string") return null;
  return /^\/a\/[A-Za-z0-9_-]{8,128}$/.test(value) ||
    /^\/projects\/[0-9a-f-]{36}\/apps\/[0-9a-f-]{36}\/run$/.test(value)
    ? value
    : null;
}

async function fetchMember(): Promise<Response> {
  return fetch(`${BASE_URL}/apps`, {
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  });
}

/** The signed-in member's apps; the access cookie lives minutes, so it is renewed once. */
export async function loadMemberApps(): Promise<MemberLoad> {
  try {
    let response = await fetchMember();
    if (response.status === 401) {
      const refreshed = await refreshSession();
      if (refreshed === "refused") return { status: "signed_out" };
      if (refreshed !== "refreshed") return { status: "failed" };
      response = await fetchMember();
    }
    if (response.status === 401) return { status: "signed_out" };
    if (!response.ok) return { status: "failed" };
    const body = (await response.json()) as Record<string, unknown>;
    const apps = Array.isArray(body.apps) ? body.apps : [];
    return {
      status: "signed_in",
      directory: {
        platform: body.platform === true,
        section: {
          key: "member",
          kind: "member",
          organization: text(body.organization),
          person: {
            name: text(body.display_name) ?? text(body.email) ?? "",
            email: text(body.email),
          },
          apps: apps.flatMap((raw): AppsPageApp[] => {
            const item = raw as Record<string, unknown>;
            const href = safeHref(item.href);
            const name = text(item.name);
            if (!href || !name) return [];
            return [
              {
                key: `member:${text(item.id) ?? href}`,
                name,
                description: text(item.description),
                logo: logo(item.logo),
                place: text(item.project_name),
                href,
                thumbnail: safeThumbnail(item.thumbnail_url),
                guest: null,
              },
            ];
          }),
        },
      },
    };
  } catch {
    return { status: "failed" };
  }
}

/** One guest's apps, read with a session they hold on one app; `null` if it no longer works. */
export async function loadGuestApps(link: string, session: string): Promise<AppsPageSection | null> {
  try {
    const response = await fetch(guestEndpoint(link, "apps"), {
      credentials: "omit",
      headers: { Accept: "application/json", Authorization: `Bearer ${session}` },
    });
    if (!response.ok) return null;
    const body = (await response.json()) as Record<string, unknown>;
    const apps = Array.isArray(body.apps) ? body.apps : [];
    const organization = text(body.organization);
    const email = text(body.email);
    return {
      key: `guest:${organization ?? ""}:${email ?? ""}`,
      kind: "guest",
      organization,
      person: { name: text(body.display_name) ?? email ?? "", email },
      apps: apps.flatMap((raw): AppsPageApp[] => {
        const item = raw as Record<string, unknown>;
        const target = text(item.link);
        const name = text(item.name);
        if (!isHostedLink(target) || !name) return [];
        return [
          {
            key: `guest:${target}`,
            name,
            description: text(item.description),
            logo: logo(item.logo),
            place: null,
            href: `/a/${target}`,
            thumbnail: null,
            guest: { fromLink: link, session, link: target },
          },
        ];
      }),
    };
  } catch {
    return null;
  }
}

/**
 * One section per guest the browser holds sessions for. A guest keeps a
 * session per app they opened, so a session whose app is already on a loaded
 * section's list belongs to that guest and is not read again; one that no
 * longer works falls through to the next.
 */
export async function loadGuestSections(env: Keep): Promise<AppsPageSection[]> {
  const sections: AppsPageSection[] = [];
  const listed = new Set<string>();
  for (const { link, session } of keptGuestSessions(env)) {
    if (listed.has(link)) continue;
    const section = await loadGuestApps(link, session);
    if (section === null || sections.some((known) => known.key === section.key)) continue;
    sections.push(section);
    for (const app of section.apps) if (app.guest) listed.add(app.guest.link);
  }
  return sections;
}

/**
 * Make sure the browser holds a session for a guest's app before opening it.
 * `false` when the app could not be opened from the session held.
 */
export async function prepareGuestApp(
  guest: NonNullable<AppsPageApp["guest"]>,
  env: Keep,
): Promise<boolean> {
  if (loadGuestSession(guest.link, env) !== null) return true;
  try {
    const response = await fetch(guestEndpoint(guest.fromLink, "open"), {
      method: "POST",
      credentials: "omit",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        Authorization: `Bearer ${guest.session}`,
      },
      body: JSON.stringify({ link: guest.link }),
    });
    if (!response.ok) return false;
    const issued = parseGuestSession(await response.json());
    if (!issued) return false;
    saveGuestSession(guest.link, issued, env);
    return true;
  } catch {
    return false;
  }
}
