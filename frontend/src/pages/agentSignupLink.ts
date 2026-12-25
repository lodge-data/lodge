import { useEffect, useState } from "react";

const CONSENT_PATH = "/oauth/authorize";

/**
 * The AI app asking to connect, by the host it returns to (claude.ai,
 * chatgpt.com), when the sign-in is for an app's connection request; else null.
 */
export function connectingAppHost(returnPath: string): string | null {
  if (!returnPath.startsWith(`${CONSENT_PATH}?`)) return null;
  const redirect = new URLSearchParams(returnPath.slice(CONSENT_PATH.length + 1)).get(
    "redirect_uri",
  );
  if (!redirect) return null;
  try {
    return new URL(redirect).hostname || null;
  } catch {
    return null;
  }
}

/** The deployment's signup link, tagged with the connecting app as its source. */
export function withConnectingApp(signupUrl: string, appHost: string): string {
  const url = new URL(signupUrl);
  url.searchParams.set("utm_medium", appHost);
  return url.toString();
}

/**
 * Where a person new to Lodge signs up when an AI app sent them to sign in,
 * or null when this is not such a sign-in or the deployment has no signup.
 */
export function useAgentSignupLink(returnPath: string): string | null {
  const appHost = connectingAppHost(returnPath);
  const [link, setLink] = useState<string | null>(null);

  useEffect(() => {
    if (!appHost) return;
    let cancelled = false;
    fetch("/api/self-serve/agent-signup")
      .then((res) => (res.ok ? (res.json() as Promise<{ url: string | null }>) : null))
      .then((body) => {
        if (!cancelled && body?.url) setLink(withConnectingApp(body.url, appHost));
      })
      .catch(() => {
        // Without the link the page still signs in; signup stays on the landing site.
      });
    return () => {
      cancelled = true;
    };
  }, [appHost]);

  return link;
}
