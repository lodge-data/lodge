/**
 * A published app, served to anyone holding its link, to the app's own users
 * signed in with the owner's accounts, to invited guests, or to members of the
 * app's own organization signed in to Lodge on this host.
 *
 * Route: /a/:token, rendered outside AuthProvider (App.tsx). The page verifies
 * the publication's stored bundle and runs it in the preview sandbox. Reader
 * credentials stay in the host; operation credentials come only from the
 * ordinary Lodge-session exchange. Human review uses the ordinary Lodge
 * session, prompting sign-in when needed. The value menu reads through the
 * publication with the viewer's app credential (PublicAppRunner). Their data
 * and credentials are never handed to app code.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { ViewAsBar } from "@/modules/viewAs/ViewAsBar";
import { useConfirmedPublicViewAs } from "./publicAppViewAs";
import {
  isPublicAppToken,
  type PublicAppCredentials,
} from "@/modules/app-workspace/publicAppBridge";
import { publicAppOperationSession } from "@/modules/app-workspace/publicAppOperationSession";
import {
  endGuestSession,
  clearGuestSession,
  isGuestSessionCredential,
  readGuestGoogleOutcome,
  readGuestLink,
  settleGuestLink,
} from "@/modules/app-workspace/publicGuestSignIn";
import {
  passwordOfferDismissed,
  readCredentialStatus,
  takeResetIntent,
  type CredentialStatus,
} from "@/modules/app-workspace/publicGuestPassword";
import { GuestPasswordSetup, type SetupIntent } from "./PublicAppGuestPasswordSetup";
import { GuestSignIn } from "./PublicAppGuestSignIn";
import { appGuestEndpoints } from "@/modules/app-workspace/guestSignInEndpoints";
import { GuestRefused, OrganizationSignIn, SignedOut } from "./PublicAppSignedOut";
import type { MemberOpened } from "./PublicAppMemberSignIn";
import { isMemberCredential } from "@/modules/app-workspace/publicOrganizationSignIn";
import { signOutMember } from "@/modules/app-workspace/publicMemberSignIn";
import {
  browserSignInEnvironment,
  readReturnedToken,
  settleReturnedToken,
  type ReturnedToken,
  createEmbedTokenSource,
  type EmbedTokenSource,
  type PublicAppAccess,
} from "@/modules/app-workspace/publicAppSignIn";
import { useI18n } from "@/lib/i18n";
import { ScopedThemeProvider } from "@/providers/ThemeProvider";
import { appThemeTokenStyle } from "@/modules/app-workspace/appTheme";
import { PublicAppCorner, PublicAppSkeleton } from "./PublicAppChrome";
import { PublicAppBadgeProvider } from "./PublicAppBadge";
import { usePublicAppAppearance } from "./publicAppAppearance";
import { PublicAppRunner } from "./PublicAppRunner";
import { AppsBar, type AppsBarViewer } from "./AppsBar";
import {
  openAsMember,
  openPublicApp,
  refreshToken,
  signInAgain,
  type LoadState,
  type PublicAppSession,
} from "./publicAppSession";

export type { PublicAppManifest } from "./publicAppSession";

interface GuestCredentialView {
  credential: string;
  status: CredentialStatus;
  /** Open when set: why the password panel is showing. */
  intent: SetupIntent | null;
}

export function PublicAppPage() {
  const { token } = useParams<{ token: string }>();
  return <PublicAppView token={token} />;
}

export function PublicAppView({ token }: { token?: string }) {
  const { t: i18nT } = useI18n();
  const [state, setState] = useState<LoadState>({ status: "loading" });
  const [guestCredential, setGuestCredential] = useState<GuestCredentialView | null>(null);
  const tokenRef = useRef<string | null>(null);
  const operationTokenRef = useRef<string | null>(null);
  const embedRef = useRef<EmbedTokenSource | null>(null);
  const refreshing = useRef<Promise<string | null> | null>(null);
  const signal = useRef<AbortSignal>(new AbortController().signal);
  const env = useMemo(() => browserSignInEnvironment(), []);
  // Read once, before anything cleans the address: a re-run effect (React runs
  // them twice in development) sees the same returned token.
  const [returned] = useState<ReturnedToken>(() =>
    isPublicAppToken(token) ? readReturnedToken(token, env) : { status: "none" },
  );
  const [guestLink] = useState<string | null>(() =>
    isPublicAppToken(token) ? readGuestLink(env) : null,
  );
  const [googleOutcome] = useState(() => readGuestGoogleOutcome(env));
  const { check: viewCheck, ...viewing } = useConfirmedPublicViewAs(
    isPublicAppToken(token) ? token : null,
  );
  const viewAs = viewCheck.status === "viewing" ? viewCheck.view : null;

  const session = useMemo<PublicAppSession | null>(() => {
    // Nothing runs until a view-as session is confirmed, and never once refused.
    if (!isPublicAppToken(token) || ["checking", "refused"].includes(viewCheck.status)) return null;
    return {
      link: token,
      env,
      returned,
      guestLink,
      viewAs,
      token: tokenRef,
      operationToken: operationTokenRef,
      get signal() {
        return signal.current;
      },
      embed: (access) => {
        if (window.parent === window || access.embed_origins.length === 0) return null;
        embedRef.current ??= createEmbedTokenSource({
          self: window,
          parent: window.parent,
          allowedOrigins: access.embed_origins,
          random: env.random,
        });
        return embedRef.current;
      },
    };
  }, [env, guestLink, returned, token, viewAs, viewCheck.status]);

  const guestEndpoints = useMemo(
    () => (isPublicAppToken(token) ? appGuestEndpoints(token, env) : null),
    [token, env],
  );

  const operationCredentials = useMemo(
    () => session ? publicAppOperationSession(session.link, operationTokenRef) : null,
    [session],
  );

  useEffect(() => {
    if (!session) {
      const { status } = viewCheck;
      if (status === "refused") setState(viewCheck);
      else setState({ status: status === "checking" ? "loading" : "unavailable" });
      return;
    }
    settleReturnedToken(session.link, session.env);
    settleGuestLink(session.env);
    const controller = new AbortController();
    signal.current = controller.signal;
    tokenRef.current = null;
    operationCredentials?.invalidate();
    setState({ status: "loading" });
    openPublicApp(session)
      .then((next) => {
        if (!controller.signal.aborted) setState(next);
      })
      .catch(() => {
        if (!controller.signal.aborted) setState({ status: "failed" });
      });
    return () => {
      controller.abort();
      operationCredentials?.invalidate();
      embedRef.current?.dispose();
      embedRef.current = null;
    };
  }, [session, operationCredentials, viewCheck]);

  useEffect(() => {
    if (state.status === "ready") document.title = state.manifest.name;
    else if (state.status === "signed_out" && state.access.app_name) {
      document.title = state.access.app_name;
    }
  }, [state]);

  const access = state.status === "ready" ? state.manifest.access : null;

  // A guest signed in with their own session may set or change a password:
  // offered once to a guest without one, opened at once after "Forgot password?".
  useEffect(() => {
    setGuestCredential(null);
    const held = tokenRef.current;
    if (!session || access?.mode !== "guest_link" || !isGuestSessionCredential(held)) {
      return;
    }
    const active = signal.current;
    void readCredentialStatus(session.link, held).then((status) => {
      if (active.aborted || status === null || tokenRef.current !== held) return;
      const intent: SetupIntent | null =
        takeResetIntent(session.link, session.env) && status.canReset
          ? "reset"
          : !status.passwordSet && !passwordOfferDismissed(session.link, session.env)
            ? "offer"
            : null;
      setGuestCredential({ credential: held, status, intent });
    });
  }, [access, session]);

  const closePasswordSetup = useCallback((changed: boolean) => {
    // The panel reports a change itself; nothing needs reading again.
    setGuestCredential((current) =>
      current && {
        ...current,
        intent: null,
        status: changed ? { ...current.status, passwordSet: true } : current.status,
      },
    );
  }, []);
  const credentials = useMemo<PublicAppCredentials | undefined>(() => {
    if (!session || !access) return undefined;
    return {
      current: () => tokenRef.current,
      signOut:
        access.mode === "guest_link"
          ? async () => {
              const held = tokenRef.current;
              tokenRef.current = null;
              operationCredentials?.invalidate();
              if (isMemberCredential(held)) {
                // A member signs out of Lodge on this host, or the page signs them straight back in.
                await signOutMember().catch(() => undefined);
              } else {
                clearGuestSession(session.link, session.env);
                if (held) await endGuestSession(session.link, held);
              }
              setState({ status: "signed_out", reason: "required", access });
            }
          : undefined,
      refresh: () => {
        const signedOut = () => {
          tokenRef.current = null;
          operationCredentials?.invalidate();
          if (access.mode !== "link") {
            setState({ status: "signed_out", reason: "expired", access });
            return;
          }
          setState({ status: "loading" });
          const active = session.signal;
          void openPublicApp(session).then((next) => {
            if (!active.aborted) setState(next);
          }).catch(() => {
            if (!active.aborted) setState({ status: "failed" });
          });
        };
        refreshing.current ??= refreshToken(session, access, signedOut).catch(() => {
          signedOut();
          return null;
        }).finally(() => {
          refreshing.current = null;
        });
        return refreshing.current;
      },
    };
  }, [access, session, operationCredentials]);

  const openMember = useCallback(
    async (signedOutAccess: PublicAppAccess): Promise<MemberOpened> => {
      if (!session) return "failed";
      const current = signal.current;
      const opened = await openAsMember(session, signedOutAccess);
      if (opened === null || opened.status === "signed_out") return "not_member";
      if (opened.status === "failed") return "failed";
      if (!current.aborted) setState(opened);
      return "opened";
    },
    [session],
  );

  /** Open the app with the guest session a password sign-in just stored. */
  const reopen = useCallback(() => {
    if (!session) return;
    setState({ status: "loading" });
    const current = signal.current;
    openPublicApp(session)
      .then((next) => {
        if (!current.aborted) setState(next);
      })
      .catch(() => {
        if (!current.aborted) setState({ status: "failed" });
      });
  }, [session]);

  const signIn = useCallback(
    (signedOutAccess: PublicAppAccess) => {
      if (!session) return;
      setState({ status: "loading" });
      const current = signal.current;
      signInAgain(session, signedOutAccess)
        .then((next) => {
          if (!current.aborted) setState(next);
        })
        .catch(() => {
          if (!current.aborted) setState({ status: "failed" });
        });
    },
    [session],
  );

  // A publication either pins one mode or leaves light or dark to its viewer.
  // The sign-in page wears the app's theme too, so the app keeps its look.
  const published =
    state.status === "ready"
      ? state.manifest.theme
      : state.status === "signed_out"
        ? state.access.theme ?? null
        : null;
  const customFavicon = published?.favicon ?? null;

  useEffect(() => {
    if (!customFavicon || typeof document === "undefined") return;
    const head = document.head;
    if (!head) return;
    const originals = Array.from(
      head.querySelectorAll<HTMLLinkElement>('link[rel~="icon"]:not([data-lodge-app-favicon])'),
    );
    for (const node of originals) node.remove();
    const link = document.createElement("link");
    link.rel = "icon";
    link.href = customFavicon;
    link.dataset.lodgeAppFavicon = "true";
    head.appendChild(link);
    return () => {
      link.remove();
      for (const node of originals) head.appendChild(node);
    };
  }, [customFavicon]);

  const { mode, pinned, toggle } = usePublicAppAppearance(published);
  // A person signed in as themselves gets the way back to their Apps page.
  const held = tokenRef.current;
  const barViewer: AppsBarViewer | null =
    state.status !== "ready" || viewAs || !token
      ? null
      : isGuestSessionCredential(held)
        ? { kind: "guest", link: token, session: held }
        : isMemberCredential(held)
          ? { kind: "member" }
          : null;
  const badge =
    state.status === "ready"
      ? state.manifest.badge ?? null
      : state.status === "signed_out"
        ? state.access.badge ?? null
        : null;

  return (
    <PublicAppBadgeProvider link={isPublicAppToken(token) ? token : null} badge={badge}>
    <ScopedThemeProvider
      resolved={mode}
      tone={published?.tone === "warm" ? "warm" : "neutral"}
    >
    <main
      className="relative flex h-dvh w-full flex-col bg-background text-foreground"
      style={state.status === "signed_out" ? appThemeTokenStyle(pinned) : undefined}
    >
      {viewAs ? (
        <ViewAsBar
          label={viewAs.label}
          withheld={viewAs.withheld}
          onEnd={() => void viewing.end()}
          ending={viewing.ending}
          error={viewing.endError}
        />
      ) : null}
      {barViewer && state.status === "ready" ? (
        <AppsBar appName={state.manifest.name} viewer={barViewer} />
      ) : null}
      <div className="min-h-0 flex-1">
      {state.status === "loading" ? (
        <PublicAppSkeleton />
      ) : state.status === "ready" && token && operationCredentials ? (
        <PublicAppRunner
          token={token}
          manifest={state.manifest}
          javascript={state.javascript}
          credentials={credentials}
          operationCredentials={operationCredentials}
          viewAs={viewAs}
          mode={mode}
        />
      ) : state.status === "refused" ? (
        <GuestRefused message={state.message} />
      ) : state.status === "signed_out" && state.access.mode === "guest_link" && token ? (
        <GuestSignIn
          endpoints={guestEndpoints ?? appGuestEndpoints(token, env)}
          access={state.access}
          reason={state.reason}
          googleOutcome={googleOutcome}
          env={env}
          onMemberSignedIn={() => openMember(state.access)}
          onPasswordSignedIn={reopen}
        />
      ) : state.status === "signed_out" && state.access.mode === "organization" && token ? (
        <OrganizationSignIn
          link={token}
          access={state.access}
          reason={state.reason}
          navigate={env.navigate}
          onSignedIn={() => openMember(state.access)}
        />
      ) : state.status === "signed_out" ? (
        <SignedOut
          reason={state.reason}
          access={state.access}
          onSignIn={() => signIn(state.access)}
        />
      ) : (
        <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
          <p className="text-sm text-foreground">
            {state.status === "unavailable"
              ? i18nT("This app is not available.")
              : i18nT("This app could not be loaded. Try again shortly.")}
          </p>
        </div>
      )}
      </div>
      {state.status === "ready" && token && guestCredential?.intent ? (
        <GuestPasswordSetup
          link={token}
          credential={guestCredential.credential}
          status={guestCredential.status}
          intent={guestCredential.intent}
          env={env}
          onClose={closePasswordSetup}
        />
      ) : null}
      <PublicAppCorner
        appearance={mode}
        onToggleAppearance={state.status === "loading" ? null : toggle}
        onManageSignIn={
          state.status === "ready" && guestCredential && !guestCredential.intent
            ? () => setGuestCredential({ ...guestCredential, intent: "manage" })
            : null
        }
      />
    </main>
    </ScopedThemeProvider>
    </PublicAppBadgeProvider>
  );
}
