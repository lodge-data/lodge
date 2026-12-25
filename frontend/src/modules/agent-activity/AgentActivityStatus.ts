
import { defineSourceText } from "@/lib/i18n";export function activityErrorText(
  result: Record<string, unknown>,
): string | null {
  const error = result.error;
  if (typeof error === "string" && error.trim()) return error;
  const detail = result.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  const message = result.message;
  return typeof message === "string" && message.trim() ? message : null;
}

export function activityNeedsAttention(entry: {
  result?: Record<string, unknown>;
  isError: boolean;
}): boolean {
  if (activityFailed(entry)) return true;
  if (!entry.result) return false;
  return (
    entry.result.blocked === true ||
    entry.result.visual_verification_unavailable === true ||
    typeof entry.result.error === "string" ||
    typeof entry.result.detail === "string"
  );
}

export function activityFailed(entry: {
  result?: Record<string, unknown>;
  isError: boolean;
}): boolean {
  if (entry.isError) return true;
  if (!entry.result) return false;
  if (entry.result.ok === false) return true;
  const returncode = entry.result.returncode;
  return typeof returncode === "number" && returncode !== 0;
}

export function activityIssueText(entry: {
  result?: Record<string, unknown>;
  isError: boolean;
}): string | null {
  if (!entry.result) return null;
  if (!entry.isError && !activityNeedsAttention(entry)) return null;
  const message =
    activityErrorText(entry.result) ??
    stringField(entry.result.visual_verification_unavailable_reason);
  const retrying = entry.result.retryable === true;
  return message
    ? defineSourceText("Tool call failed{value0}: {value1}", { value0: retrying ? defineSourceText(", retrying") : "", value1: message })
    : defineSourceText("Tool call failed{value0}", { value0: retrying ? defineSourceText(", retrying") : "" });
}

function stringField(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}
