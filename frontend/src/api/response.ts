import { AI_NOT_CONFIGURED, announceAINotConfigured } from "./aiNotConfigured";
import {
  announceLoginIdentityChanged,
  parseLoginIdentityChanged,
} from "./loginIdentityChanged";
import {
  FREE_LIMIT_REACHED,
  announceFreeLimit,
  announcePlanRefusal,
  parseFreeLimitRefusal,
  isPlanRefusalCode,
} from "./planRefusal";
import type { ApiError } from "./types";
import { defineText, sourceText, type LocalizedText } from "@/lib/i18n";
import { safeErrorMessage } from "@/lib/errorDisplay";

let apiErrorTranslator: (message: string) => string = (message) => message;

/** Translate a message shown outside React, such as a toast. */
export function translateApiText(message: string): string {
  return apiErrorTranslator(message);
}

export function setApiErrorTranslator(
  translator: ((message: string) => string) | null,
): void {
  apiErrorTranslator = translator ?? ((message) => message);
}

export class ApiRequestError extends Error {
  status: number;
  detail?: string;
  rawDetail?: unknown;
  body?: unknown;

  constructor(err: ApiError) {
    super(apiErrorTranslator(safeErrorMessage(sourceText(err.message))));
    this.name = "ApiRequestError";
    this.status = err.status;
    this.detail = err.detail
      ? apiErrorTranslator(safeErrorMessage(err.detail))
      : undefined;
    this.rawDetail = err.rawDetail;
    this.body = err.body;
  }
}

/** A structured error's ``code`` (a ``{code, message}`` detail), if it has one. */
export function apiErrorCode(error: unknown): string | undefined {
  if (!(error instanceof ApiRequestError)) return undefined;
  const detail = error.rawDetail as { code?: unknown } | null | undefined;
  return typeof detail?.code === "string" ? detail.code : undefined;
}

/** Whether ``error`` is an API answer with one of ``statuses``. */
export function hasApiStatus(error: unknown, ...statuses: number[]): boolean {
  return error instanceof ApiRequestError && statuses.includes(error.status);
}

function formatErrorValue(value: unknown): string | undefined {
  if (value == null) return undefined;
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (Array.isArray(value)) {
    return value
      .map((item) => {
        if (
          item &&
          typeof item === "object" &&
          "msg" in item &&
          typeof item.msg === "string"
        ) {
          const loc =
            "loc" in item && Array.isArray(item.loc)
              ? item.loc
                  .filter((part: unknown) => part !== "query")
                  .map((part: unknown) => String(part))
                  .join(".")
              : "";
          return loc ? `${loc}: ${item.msg}` : item.msg;
        }
        return formatErrorValue(item);
      })
      .filter((item): item is string => Boolean(item))
      .join("; ");
  }
  // A structured error (`{code, message, ...}`) reads as its message, not as JSON.
  const message = (value as { message?: unknown }).message;
  if (typeof message === "string" && message) return message;
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

/** The last-resort message for a failure with no body to explain it. HTTP/2
 *  carries no status text, so a server error page or a proxy limit would
 *  otherwise surface as an empty toast. */
function statusMessage(res: Response): LocalizedText {
  return (
    res.statusText ||
    defineText("Request failed (HTTP {value0})", { value0: res.status })
  );
}

/** The server's `Retry-After` header as the structured detail's
 *  `retry_after_seconds`, the one place callers read a retry hint from. A
 *  plain-text detail is left as it is. */
function withRetryAfter(rawDetail: unknown, res: Response): unknown {
  const seconds = Number(res.headers.get("Retry-After") ?? Number.NaN);
  if (!Number.isFinite(seconds) || seconds < 0) return rawDetail;
  if (rawDetail != null && typeof rawDetail !== "object") return rawDetail;
  const structured = (rawDetail ?? {}) as Record<string, unknown>;
  return typeof structured.retry_after_seconds === "number"
    ? structured
    : { ...structured, retry_after_seconds: seconds };
}

export async function handleResponse<T>(res: Response): Promise<T> {
  if (res.ok) {
    if (res.status === 204) return undefined as T;
    return res.json() as Promise<T>;
  }

  let parsed: { message?: unknown; detail?: unknown } = {};
  try {
    parsed = await res.json();
  } catch {
    // No/invalid JSON body — fall through with empty parsed.
  }
  const detail = formatErrorValue(parsed.detail);
  const body: ApiError = {
    status: res.status,
    message: formatErrorValue(parsed.message) ?? detail ?? statusMessage(res),
    detail,
    rawDetail: withRetryAfter(parsed.detail, res),
    body: parsed,
  };
  const error = new ApiRequestError(body);
  const code = apiErrorCode(error);
  if (res.status === 409 && code === AI_NOT_CONFIGURED) {
    announceAINotConfigured(error.detail ?? error.message, apiErrorTranslator);
  }
  if (res.status === 409) {
    const changed = parseLoginIdentityChanged(error.rawDetail);
    if (changed) announceLoginIdentityChanged(changed);
  }
  if (res.status === 402 && isPlanRefusalCode(code)) {
    announcePlanRefusal(
      code,
      error.detail ?? error.message,
      apiErrorTranslator,
    );
  }
  if (res.status === 402 && code === FREE_LIMIT_REACHED) {
    announceFreeLimit(
      error.detail ?? error.message,
      parseFreeLimitRefusal(error.rawDetail),
      apiErrorTranslator,
    );
  }
  throw error;
}

export async function handleArrayBufferResponse(
  res: Response,
): Promise<ArrayBuffer> {
  if (res.ok) {
    const contentType = res.headers.get("Content-Type") ?? "";
    if (res.status === 202 && contentType.includes("application/json")) {
      let parsed: { message?: unknown; detail?: unknown } = {};
      try {
        parsed = await res.json();
      } catch {
        // Fall through to a structured accepted-but-not-ready error.
      }
      const rawDetail = parsed.detail ?? parsed;
      throw new ApiRequestError({
        status: res.status,
        message:
          formatErrorValue(parsed.message) ??
          formatErrorValue(rawDetail) ??
          statusMessage(res),
        detail: formatErrorValue(rawDetail),
        rawDetail,
        body: parsed,
      });
    }
    return res.arrayBuffer();
  }
  await handleResponse<never>(res);
  throw new ApiRequestError({
    status: res.status,
    message: statusMessage(res),
  });
}

/**
 * The most actionable sentence an error carries: the server's ``detail``
 * when there is one, then ``Error.message``, then ``fallback`` so callers
 * always have a non-empty string to show.
 */
export function extractErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiRequestError) return err.detail ?? err.message;
  if (err instanceof Error) return safeErrorMessage(err.message);
  return fallback;
}
