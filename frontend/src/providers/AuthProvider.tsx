import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { SESSION_EXPIRED_EVENT, apiFetch, refreshSession } from "@/api/client";
import { watchOrganization } from "./organization";
import type { User } from "@/api/types";
import { clearOfflineCache } from "@/lib/offline/clearOfflineCache";
import { publishAuthBoundary } from "@/lib/authBoundary";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { Button } from "@/components/ui/button";


interface MfaChallenge {
  challenge_token: string;
  email: string;
}

interface LoginResult {
  // Set when login completed with cookies (no MFA required).
  user: User | null;
  // Set when the user has confirmed TOTP — frontend prompts for the
  // code and posts /auth/mfa/verify with the challenge token.
  mfa: MfaChallenge | null;
}

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<LoginResult>;
  verifyMfa: (challengeToken: string, code: string) => Promise<User>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);
const CURRENT_USER_DEDUPE_MS = 1_000;

let currentUserRequest: Promise<User | null> | null = null;
let currentUserSnapshot: { user: User | null; storedAt: number } | null = null;
// Explicit authentication transitions supersede older in-flight checks.
let authGeneration = 0;

function rememberCurrentUser(user: User | null, generation?: number): User | null {
  if (generation !== undefined && generation !== authGeneration)
    return currentUserSnapshot?.user ?? null;
  if (generation === undefined) authGeneration += 1;
  currentUserSnapshot = { user, storedAt: Date.now() };
  return user;
}

/** The session check. The access cookie lives 30 minutes and the refresh
 * cookie a week, so a tab opened after a break finds only the refresh
 * cookie: a 401 is retried once after a refresh, and only a refused refresh
 * means the person must sign in again. Plain fetch for the check itself, not
 * apiFetch, so it cannot start apiFetch's own refresh-and-retry. */
async function fetchSessionCheck(base: string): Promise<Response> {
  const check = () => fetch(`${base}/auth/me`, { credentials: "include" });
  const first = await check();
  if (first.status !== 401) return first;
  const outcome = await refreshSession();
  if (outcome === "refused") return first;
  if (outcome === "failed") {
    throw new Error(defineSourceText("Session refresh failed"));
  }
  return check();
}

function fetchCurrentUser(force = false): Promise<User | null> {
  if (!force && currentUserSnapshot) {
    const age = Date.now() - currentUserSnapshot.storedAt;
    if (age <= CURRENT_USER_DEDUPE_MS)
      return Promise.resolve(currentUserSnapshot.user);
  }
  if (currentUserRequest) return currentUserRequest;
  const generation = authGeneration;
  const BASE = import.meta.env.VITE_API_URL ?? "/api";
  currentUserRequest = fetchSessionCheck(BASE)
    .then(async (res) => {
      if (res.status === 401 || res.status === 403)
        return rememberCurrentUser(null, generation);
      if (!res.ok)
        throw new Error(
          defineSourceText("Session check failed ({value0})", {
            value0: res.status,
          }),
        );
      const data = await res.json();
      if (!data || typeof data.user_id !== "string" || !data.user_id)
        throw new Error(
          defineSourceText("Session check returned an invalid response"),
        );
      return rememberCurrentUser(data as User, generation);
    })
    .catch((cause: unknown) => {
      if (generation !== authGeneration) return currentUserSnapshot?.user ?? null;
      currentUserSnapshot = null;
      throw cause;
    })
    .finally(() => {
      currentUserRequest = null;
    });
  return currentUserRequest;
}

/** The signed-in Lodge user, read through the same deduplicated session check
 * the provider makes, for code outside React (such as an app preview's
 * dispatcher). Null when nobody is signed in. */
// eslint-disable-next-line react-refresh/only-export-components
export function readSessionUser(): Promise<User | null> {
  return fetchCurrentUser();
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  const [user, setUser] = useState<User | null>(null);
  useEffect(() => user ? watchOrganization(user) : undefined, [user]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchUser = useCallback(async (force = false) => {
    setLoading(true);
    try {
      // Use plain fetch (not apiFetch) to avoid auto-refresh loop on initial load.
      // The module-level request/cache keeps React StrictMode remounts and
      // parallel auth consumers from turning one session check into duplicates.
      const nextUser = await fetchCurrentUser(force);
      setError(null);
      if (nextUser) {
        publishAuthBoundary(true);
        setUser(nextUser);
      } else {
        publishAuthBoundary(false);
        setUser(null);
      }
    } catch (cause: unknown) {
      setError(
        cause instanceof Error && cause.message
          ? cause.message
          : defineSourceText("Session check failed"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // The async session read owns the state transition after the request settles.
    fetchUser();
  }, [fetchUser]);

  useEffect(() => {
    // The api client fires this when /auth/refresh itself answers 401/403 —
    // the session is definitively dead. Clearing the user is what unmounts
    // every poller and routes to /login; without it an idle expired tab
    // polls 401s forever.
    const onSessionExpired = () => {
      publishAuthBoundary(false);
      rememberCurrentUser(null);
      setUser(null);
      setError(null);
      setLoading(false);
    };
    window.addEventListener(SESSION_EXPIRED_EVENT, onSessionExpired);
    return () =>
      window.removeEventListener(SESSION_EXPIRED_EVENT, onSessionExpired);
  }, []);

  const login = useCallback(
    async (email: string, password: string): Promise<LoginResult> => {
      // Backend sets httpOnly cookies on successful login WITHOUT MFA.
      // When the user has TOTP enrolled, the response carries
      // mfa_required + challenge_token and the frontend prompts for
      // a 6-digit code via verifyMfa() before cookies are issued.
      const data = await apiFetch<
        User & { mfa_required?: boolean; challenge_token?: string | null }
      >("/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      if (data.mfa_required && data.challenge_token) {
        return {
          user: null,
          mfa: { challenge_token: data.challenge_token, email: data.email },
        };
      }
      const { mfa_required: _mfa, challenge_token: _ct, ...userFields } = data;
      void _mfa;
      void _ct;
      publishAuthBoundary(true);
      setError(null);
      const account = userFields.tenant_id ? await fetchCurrentUser(true) : userFields;
      setUser(rememberCurrentUser(account));
      return { user: account, mfa: null };
    },
    [],
  );

  const verifyMfa = useCallback(
    async (challengeToken: string, code: string) => {
      // Trades the short-lived challenge token for the actual auth
      // cookie pair. Server-side, /auth/mfa/verify validates the
      // 6-digit code (or a recovery code) and sets the cookie before
      // returning the user fields.
      const data = await apiFetch<User>("/auth/mfa/verify", {
        method: "POST",
        body: JSON.stringify({ challenge_token: challengeToken, code }),
      });
      publishAuthBoundary(true);
      setError(null);
      const account = data.tenant_id ? await fetchCurrentUser(true) : data;
      if (!account) throw new Error(defineSourceText("Sign in again"));
      setUser(rememberCurrentUser(account));
      return account;
    },
    [],
  );

  const logout = useCallback(async () => {
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } catch {
      // Best effort -- cookies will expire eventually regardless.
    }
    publishAuthBoundary(false);
    rememberCurrentUser(null);
    setUser(null);
    setError(null);
    // Purge any read-snapshot caches from the SW so a different
    // operator on this browser cannot read the previous session's
    // documents while offline.
    clearOfflineCache();
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith("lodge.asset-tabs.")) sessionStorage.removeItem(key);
    }
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      loading,
      login,
      verifyMfa,
      logout,
      refresh: () => fetchUser(true),
    }),
    [fetchUser, loading, login, logout, user, verifyMfa],
  );

  return (
    <AuthContext.Provider value={value}>
      {error !== null ? (
        <div className="flex min-h-screen flex-col items-center justify-center gap-3 p-4 text-center">
          <div role="alert">
            <p className="text-sm font-medium">{t("Could not verify your session")}</p>
            <p className="mt-1 max-h-40 max-w-md overflow-y-auto break-words text-xs text-muted-foreground">{error}</p>
          </div>
          <Button
            size="sm"
            variant="outline"
            disabled={loading}
            onClick={() => void fetchUser(true)}
          >
            {loading ? t("Checking session…") : t("Retry")}
          </Button>
        </div>
      ) : children}
    </AuthContext.Provider>
  );
}

export function ScopedAuthProvider({
  user,
  children,
}: {
  user: User | null;
  children: ReactNode;
}) {
  const unavailable = async (): Promise<never> => {
    throw new Error(
      defineSourceText("Authentication changes are unavailable in an embedded network."),
    );
  };
  const value: AuthContextValue = {
    user,
    loading: false,
    login: unavailable,
    verifyMfa: unavailable,
    logout: async () => undefined,
    refresh: async () => undefined,
  };
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error(defineSourceText("useAuth must be used within AuthProvider"));
  return ctx;
}
