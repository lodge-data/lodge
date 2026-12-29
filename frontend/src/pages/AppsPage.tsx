/**
 * The Apps page: every app the person can open, and nothing else.
 *
 * Route: /apps, rendered outside AuthProvider and the platform's chrome
 * (App.tsx), like a hosted app's page. A member signed in to Lodge on this host
 * sees their organization's apps that admit them and their projects' apps; a
 * guest sees the apps they were granted, from the sessions this browser kept;
 * a person who is both sees both. "Open Lodge" shows only to people who also
 * work in the platform. The apps can be searched, filtered, grouped and
 * starred (`appsPageView`).
 *
 * Signed out, the page signs a guest in for the organization the address names
 * (`?org=<slug>`, or the custom domain it is opened on) with the same card a
 * hosted app shows, which also signs members in to Lodge. An emailed link to
 * this page lands here with its secret and app in the fragment; the page
 * removes them from the address before anything else and exchanges the secret.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";
import { loadPublicBranding } from "@/hooks/useBranding";
import {
  appsPageGuestEndpoints,
  appsPageRoute,
} from "@/modules/app-workspace/guestSignInEndpoints";
import {
  clearGuestSession,
  endGuestSession,
  isHostedLink,
  keptGuestSessions,
  readGuestGoogleOutcome,
  readGuestLink,
  redeemGuestLink,
  saveGuestSession,
  settleGuestLink,
  type GuestGoogleOutcome,
} from "@/modules/app-workspace/publicGuestSignIn";
import { signOutMember } from "@/modules/app-workspace/publicMemberSignIn";
import type { PublicAppAccess } from "@/modules/app-workspace/publicAppSignIn";
import {
  loadGuestSections,
  loadMemberApps,
  type AppsPageSection,
} from "@/modules/apps-page/appsPageData";
import { GuestSignIn } from "./PublicAppGuestSignIn";
import type { MemberOpened } from "./PublicAppMemberSignIn";
import { AppsPageDirectory } from "./AppsPageDirectory";
import { AppsPageHeader } from "./AppsPageHeader";

const ORG_PARAM = "org";
/** The fragment naming the app an emailed Apps page link signs in to. */
const APP_FRAGMENT = "lodge_guest_app";
const SLUG = /^[a-z0-9][a-z0-9-]{0,63}$/;

type PageState =
  | { status: "loading" }
  | { status: "failed" }
  | { status: "signed_out" }
  | { status: "ready"; sections: AppsPageSection[]; platform: boolean };

interface Organization {
  slug: string;
  name: string;
  googleSignIn: boolean;
}

function browserEnv() {
  return {
    keep: window.localStorage,
    now: () => Date.now(),
    navigate: (url: string) => window.location.assign(url),
  };
}

/** The emailed link's secret and the app it signs in to, if the address carries both. */
function readReturnedLink(): { secret: string; link: string } | null {
  const secret = readGuestLink({ location: window.location });
  const link = new URLSearchParams(window.location.hash.replace(/^#/, "")).get(APP_FRAGMENT);
  return secret && isHostedLink(link) ? { secret, link } : null;
}

async function loadOrganization(slug: string): Promise<Organization | null> {
  try {
    const response = await fetch(appsPageRoute(slug, ""), {
      credentials: "omit",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) return null;
    const body = (await response.json()) as { name?: unknown; google_sign_in?: unknown };
    return typeof body.name === "string"
      ? { slug, name: body.name, googleSignIn: body.google_sign_in === true }
      : null;
  } catch {
    return null;
  }
}

async function loadEverything(env: ReturnType<typeof browserEnv>): Promise<PageState> {
  const [member, guests] = await Promise.all([loadMemberApps(), loadGuestSections(env)]);
  if (member.status === "failed" && guests.length === 0) return { status: "failed" };
  const sections = [
    ...(member.status === "signed_in" ? [member.directory.section] : []),
    ...guests,
  ];
  if (sections.length === 0) return { status: "signed_out" };
  return {
    status: "ready",
    sections,
    platform: member.status === "signed_in" && member.directory.platform,
  };
}

export function AppsPage() {
  const { t: i18nT } = useI18n();
  const env = useMemo(() => browserEnv(), []);
  const [state, setState] = useState<PageState>({ status: "loading" });
  const [organization, setOrganization] = useState<Organization | null>(null);
  const [brandLogo, setBrandLogo] = useState<string | null>(null);
  // Read once, before anything cleans the address.
  const [returned] = useState(readReturnedLink);
  const [googleOutcome] = useState<GuestGoogleOutcome | null>(() =>
    readGuestGoogleOutcome({ location: window.location }),
  );
  const [linkRefused, setLinkRefused] = useState(false);

  const signInEndpoints = useMemo(
    () => (organization ? appsPageGuestEndpoints(organization.slug, env) : null),
    [organization, env],
  );

  const reload = useCallback(async () => {
    setState({ status: "loading" });
    setState(await loadEverything(env));
  }, [env]);

  useEffect(() => {
    document.title = i18nT("Apps");
    settleGuestLink({ location: window.location, history: window.history });
    let active = true;
    void (async () => {
      if (returned) {
        const session = await redeemGuestLink(returned.link, returned.secret);
        if (session) saveGuestSession(returned.link, session, env);
        else if (active) setLinkRefused(true);
      }
      // The apps do not wait on branding; only the organization's sign-in does.
      const named = new URLSearchParams(window.location.search).get(ORG_PARAM);
      const organizationFound = loadPublicBranding()
        .catch(() => null)
        .then((branding) => {
          if (branding?.custom_domain && branding.logo_url && active) {
            setBrandLogo(branding.logo_url);
          }
          const slug = named && SLUG.test(named) ? named : (branding?.organization_slug ?? null);
          return slug ? loadOrganization(slug) : null;
        });
      const [found, loaded] = await Promise.all([organizationFound, loadEverything(env)]);
      if (!active) return;
      setOrganization(found);
      setState(loaded);
    })();
    return () => {
      active = false;
    };
  }, [env, i18nT, returned]);

  const signOut = useCallback(async () => {
    setState({ status: "loading" });
    await Promise.all([
      signOutMember().catch(() => undefined),
      ...keptGuestSessions(env).map(async ({ link, session }) => {
        clearGuestSession(link, env);
        await endGuestSession(link, session);
      }),
    ]);
    setState(await loadEverything(env));
  }, [env]);

  const memberSignedIn = useCallback(async (): Promise<MemberOpened> => {
    const loaded = await loadEverything(env);
    if (loaded.status !== "ready") return "not_member";
    setState(loaded);
    return "opened";
  }, [env]);

  if (state.status === "ready") {
    return (
      <AppsPageDirectory
        sections={state.sections}
        platform={state.platform}
        brandLogo={brandLogo}
        env={env}
        onSignOut={() => void signOut()}
      />
    );
  }

  return (
    <div className="flex h-dvh w-full flex-col bg-background text-foreground">
      <AppsPageHeader
        brandLogo={brandLogo}
        organization={organization?.name ?? null}
        person={null}
        platform={false}
        onSignOut={() => void signOut()}
      />
      <main className="min-h-0 flex-1 overflow-y-auto">
        {state.status === "loading" ? (
          <AppsSkeleton />
        ) : state.status === "failed" ? (
          <Centered>
            <p className="text-sm">{i18nT("Your apps could not be loaded. Try again shortly.")}</p>
            <Button size="sm" variant="outline" onClick={() => void reload()}>
              {i18nT("Try again")}
            </Button>
          </Centered>
        ) : organization ? (
          <GuestSignIn
            access={organizationAccess(organization)}
            reason={linkRefused ? "rejected" : "required"}
            googleOutcome={googleOutcome}
            env={env}
            endpoints={signInEndpoints ?? appsPageGuestEndpoints(organization.slug, env)}
            place="apps_page"
            onMemberSignedIn={memberSignedIn}
            onPasswordSignedIn={() => void reload()}
          />
        ) : (
          <Centered>
            <p className="max-w-sm text-sm">{i18nT("Sign in to see your apps.")}</p>
            <Button asChild size="sm">
              <a href={`/login?${new URLSearchParams({ next: "/apps" })}`}>{i18nT("Sign in")}</a>
            </Button>
            <p className="max-w-sm text-xs text-muted-foreground">
              {i18nT("Invited as a guest? Open the link in your invitation email.")}
            </p>
          </Centered>
        )}
      </main>
    </div>
  );
}

/** The card's access for an organization's Apps page: guests sign in by link. */
function organizationAccess(organization: Organization): PublicAppAccess {
  return {
    mode: "guest_link",
    sign_in_url: null,
    embed_origins: [],
    app_name: organization.name,
    google_sign_in: organization.googleSignIn,
    badge: null,
  };
}

function Centered({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
      {children}
    </div>
  );
}

function AppsSkeleton() {
  return (
    <div
      className="mx-auto grid w-full max-w-[88rem] grid-cols-[repeat(auto-fill,minmax(min(100%,15rem),1fr))] gap-x-5 gap-y-6 px-4 py-6 sm:px-6"
      aria-busy="true"
    >
      {Array.from({ length: 8 }, (_, index) => (
        <div key={index} className="flex flex-col gap-2">
          <Skeleton className="aspect-[16/10] w-full rounded-lg" />
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-3 w-3/4" />
        </div>
      ))}
    </div>
  );
}
