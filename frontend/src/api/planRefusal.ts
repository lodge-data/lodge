import { toast } from "sonner";

import { AI_NOT_CONFIGURED, AI_SETTINGS_PATH } from "@/api/aiNotConfigured";
import { defineText, sourceText } from "@/lib/i18n";
import { safeReturnPath } from "@/lib/returnPath";

/** Where every plan refusal sends an administrator. Mirrors
 *  backend/modules/metering/write_gate.py::BILLING_PAGE. */
export const BILLING_PAGE = "/admin/billing-usage";

/** The window event that asks the app shell's upgrade dialog to open. */
export const OPEN_UPGRADE_EVENT = "lodge:open-upgrade";

/** Open the plan picker in place, so an upgrade is one click from wherever
 *  the person is. The app shell's upgrade host answers the event (by
 *  cancelling it) when the caller can upgrade this organization. When no one
 *  answers (no permission, or a page outside the shell), go to `fallback`. */
export function openUpgrade(fallback: string = BILLING_PAGE): void {
  const answered = !window.dispatchEvent(
    new CustomEvent(OPEN_UPGRADE_EVENT, { cancelable: true }),
  );
  if (!answered) window.location.assign(fallback);
}

/** The 402 codes a self-serve organization gets at its plan's limits or past
 *  its plan's features (backend/modules/billing/plan_limits.py and
 *  plan_features.py). Each carries a `message` and a `billing_url`. */
export const PLAN_REFUSAL_CODES = [
  "user_limit_reached",
  "project_limit_reached",
  "plan_feature_unavailable",
] as const;

export type PlanRefusalCode = (typeof PLAN_REFUSAL_CODES)[number];

const PLAN_REFUSAL_CODE_SET: ReadonlySet<string> = new Set(PLAN_REFUSAL_CODES);

export function isPlanRefusalCode(
  code: string | undefined,
): code is PlanRefusalCode {
  return code !== undefined && PLAN_REFUSAL_CODE_SET.has(code);
}

/** Tell the user, once per refusal burst, what the plan does not include,
 *  with "Upgrade" (the plan picker in place, or Billing & Usage for someone
 *  who cannot change the plan). The screen that made the call still gets
 *  the error, so it can show the message where the action was. */
export function announcePlanRefusal(
  code: PlanRefusalCode,
  message: string,
  translate: (text: string) => string,
): void {
  toast.error(message, {
    id: code,
    action: {
      label: translate(sourceText(UPGRADE_LABEL)),
      onClick: () => openUpgrade(),
    },
  });
}

/** The 402 code a Free organization gets when it reaches one of its monthly
 *  allowances (backend/modules/billing/free_plan.py). It carries a `message`,
 *  a `billing_url`, and, when the AI allowance ran out, an `ai_settings_url`. */
export const FREE_LIMIT_REACHED = "free_limit_reached";
/** The code a Free organization's chat and background jobs carry once this
 *  month's included AI is used and no AI key of its own is saved. */
export const FREE_AI_LIMIT_REACHED = "free_ai_limit_reached";
/** Whether a failure with this code is one the organization fixes in
 *  settings (its own AI, or an upgrade), so a failure view can show the
 *  action instead of hiding it behind a disclosure. */
export function hasSettingsFix(errorCode: string | null | undefined): boolean {
  return errorCode === AI_NOT_CONFIGURED || errorCode === FREE_AI_LIMIT_REACHED;
}
export const UPGRADE_LABEL = defineText("Upgrade");
export const USE_OWN_AI_KEY_LABEL = defineText("Use your own AI key");

/** What a free-limit refusal names: the allowance and where its actions go.
 *  The server names the links, but only a path on this site is followed, so
 *  a refusal cannot send anyone elsewhere. */
export interface FreeLimitRefusal {
  resource: string;
  billingUrl: string;
  aiSettingsUrl: string | null;
}

export function parseFreeLimitRefusal(detail: unknown): FreeLimitRefusal {
  const fields = (detail ?? {}) as {
    resource?: unknown;
    billing_url?: unknown;
    ai_settings_url?: unknown;
  };
  const path = (value: unknown) =>
    typeof value === "string" ? safeReturnPath(value) : null;
  const offersAiKey =
    fields.ai_settings_url !== undefined && fields.ai_settings_url !== null;
  return {
    resource: typeof fields.resource === "string" ? fields.resource : "",
    billingUrl: path(fields.billing_url) ?? BILLING_PAGE,
    aiSettingsUrl: offersAiKey
      ? (path(fields.ai_settings_url) ?? AI_SETTINGS_PATH)
      : null,
  };
}

/** Tell the user, once per refusal burst for each allowance, which free
 *  allowance ran out, with "Upgrade" (the plan picker in place) and, for AI,
 *  "Use your own AI key". The
 *  screen that made the call still gets the error, so it can show the
 *  message where the action was. */
export function announceFreeLimit(
  message: string,
  refusal: FreeLimitRefusal,
  translate: (text: string) => string,
): void {
  const { billingUrl, aiSettingsUrl } = refusal;
  toast.error(message, {
    id: `${FREE_LIMIT_REACHED}:${refusal.resource}`,
    action: {
      label: translate(sourceText(UPGRADE_LABEL)),
      onClick: () => openUpgrade(billingUrl),
    },
    ...(aiSettingsUrl
      ? {
          cancel: {
            label: translate(sourceText(USE_OWN_AI_KEY_LABEL)),
            onClick: () => window.location.assign(aiSettingsUrl),
          },
        }
      : {}),
  });
}
