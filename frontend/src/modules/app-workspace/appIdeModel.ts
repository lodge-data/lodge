import { ApiRequestError } from "@/api/client";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type AppIdeSaveFailureKind =
  | "conflict"
  | "expired"
  | "invalid_workspace"
  | "runtime_unavailable"
  | "session_missing"
  | "unknown";

export interface AppIdeSaveFailure {
  kind: AppIdeSaveFailureKind;
  message: LocalizedText;
  restartSession: boolean;
}

const SAVE_FAILURE_BY_CODE: Record<
  string,
  Pick<AppIdeSaveFailure, "kind" | "restartSession">
> = {
  app_ide_revision_conflict: { kind: "conflict", restartSession: false },
  app_ide_session_expired: { kind: "expired", restartSession: true },
  app_ide_session_missing: { kind: "session_missing", restartSession: true },
  app_ide_workspace_invalid: {
    kind: "invalid_workspace",
    restartSession: false,
  },
  app_ide_runtime_unavailable: {
    kind: "runtime_unavailable",
    restartSession: false,
  },
  app_ide_runtime_timeout: {
    kind: "runtime_unavailable",
    restartSession: false,
  },
};

export function appIdeErrorMessage(error: unknown, fallback: string): string {
  if (!(error instanceof ApiRequestError)) {
    return error instanceof Error ? error.message : fallback;
  }
  const raw = error.rawDetail as { message?: unknown } | null;
  return (
    (typeof raw?.message === "string" ? raw.message : null) ??
    error.detail ??
    error.message
  );
}

export function appIdeSaveFailure(error: unknown): AppIdeSaveFailure {
  if (!(error instanceof ApiRequestError)) {
    return {
      kind: "unknown",
      message:
        error instanceof Error
          ? error.message
          : defineText("App source was not saved."),
      restartSession: false,
    };
  }
  const raw = error.rawDetail as { code?: unknown; message?: unknown } | null;
  const code = typeof raw?.code === "string" ? raw.code : null;
  const coded = code ? SAVE_FAILURE_BY_CODE[code] : undefined;
  const message = appIdeErrorMessage(error, "App source was not saved.");
  if (coded) return { ...coded, message };

  const normalized = message.toLowerCase();
  if (error.status === 404) {
    return { kind: "session_missing", message, restartSession: true };
  }
  if (normalized.includes("session expired")) {
    return { kind: "expired", message, restartSession: true };
  }
  if (normalized.includes("revision conflict")) {
    return { kind: "conflict", message, restartSession: false };
  }
  if (
    normalized.includes("flush") ||
    normalized.includes("acknowledgement") ||
    normalized.includes("timed out")
  ) {
    return { kind: "runtime_unavailable", message, restartSession: false };
  }
  if (error.status === 409) {
    return { kind: "invalid_workspace", message, restartSession: false };
  }
  return { kind: "unknown", message, restartSession: false };
}

export function safeIdeLaunchUrl(
  value: string,
  parentOrigin?: string,
): string | null {
  try {
    const url = new URL(value);
    const loopback =
      url.hostname === "localhost" ||
      url.hostname === "127.0.0.1" ||
      url.hostname === "[::1]";
    if (
      (url.protocol !== "https:" && !(url.protocol === "http:" && loopback)) ||
      url.username ||
      url.password ||
      (parentOrigin !== undefined && url.origin === parentOrigin)
    ) {
      return null;
    }
    return url.toString();
  } catch {
    return null;
  }
}

export function ideSessionExpiryDelay(
  expiresAt: string,
  now = Date.now(),
): number {
  const expiry = Date.parse(expiresAt);
  if (!Number.isFinite(expiry)) return 0;
  return Math.max(0, expiry - now);
}
