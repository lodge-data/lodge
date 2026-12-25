import { useEffect, useRef, useState } from "react";
import type { PostHog } from "posthog-js/dist/module.full.no-external";
import { useLocation } from "react-router-dom";
import type { AnalyticsSettings, User } from "@/api/types";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useAuth } from "@/providers/AuthProvider";
import { posthogConfig } from "@/lib/analytics/config";
import { setAnalyticsClient } from "@/lib/analytics/client";

const POSTHOG_KEY = (import.meta.env.VITE_POSTHOG_KEY ?? "").trim();

async function loadAnalytics(): Promise<AnalyticsSettings | null> {
  const response = await fetch(`${import.meta.env.VITE_API_URL ?? "/api"}/auth/analytics`, {
    credentials: "include",
  });
  if (!response.ok) return null;
  return (await response.json()) as AnalyticsSettings;
}

async function startPostHog(settings: AnalyticsSettings): Promise<PostHog> {
  const { default: posthog } = await import("posthog-js/dist/module.full.no-external");
  posthog.init(
    POSTHOG_KEY,
    posthogConfig({ sessionReplay: settings.session_replay, environment: import.meta.env.MODE }),
  );
  return posthog;
}

function identify(posthog: PostHog, user: User, settings: AnalyticsSettings): void {
  posthog.identify(user.user_id, {
    email: user.email,
    name: user.display_name,
    signup_source: settings.self_serve ? "self_serve" : "managed",
  });
  if (user.tenant_id) {
    posthog.group("tenant", user.tenant_id, {
      plan: settings.plan,
      billing_state: settings.billing_state,
      self_serve: settings.self_serve,
    });
  }
}

/**
 * Product analytics for the signed-in app.
 *
 * Loads PostHog (code-split, so signed-out and disabled sessions never
 * download it) once the session says analytics is on, identifies the user,
 * groups events under their tenant, stamps the active project on every
 * event and records a pageview per route change.
 */
export function AnalyticsProvider() {
  const { user } = useAuth();
  const { activeProjectId } = useActiveProject();
  const location = useLocation();
  const [posthog, setPosthog] = useState<PostHog | null>(null);
  const identifiedRef = useRef<string | null>(null);
  const userId = user?.user_id ?? null;

  useEffect(() => {
    if (!POSTHOG_KEY || !user) return;
    let cancelled = false;
    void (async () => {
      try {
        const settings = await loadAnalytics();
        if (cancelled || !settings?.enabled) return;
        const instance = posthog ?? (await startPostHog(settings));
        if (cancelled) return;
        if (identifiedRef.current !== user.user_id) {
          identify(instance, user, settings);
          identifiedRef.current = user.user_id;
        }
        setAnalyticsClient(instance);
        setPosthog(instance);
      } catch (cause) {
        console.warn("[analytics] PostHog did not start", cause);
      }
    })();
    return () => {
      cancelled = true;
    };
    // The user object is replaced on every session read; the id decides.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userId]);

  useEffect(() => {
    if (userId || !posthog || identifiedRef.current === null) return;
    // Signed out: forget the person so the next sign-in on this browser is
    // not merged into them.
    posthog.reset();
    identifiedRef.current = null;
    setAnalyticsClient(null);
  }, [posthog, userId]);

  useEffect(() => {
    if (!posthog || !userId) return;
    if (activeProjectId) posthog.register({ project_id: activeProjectId });
    else posthog.unregister("project_id");
  }, [activeProjectId, posthog, userId]);

  useEffect(() => {
    if (!posthog || !userId) return;
    posthog.capture("$pageview");
  }, [location.pathname, posthog, userId]);

  return null;
}
