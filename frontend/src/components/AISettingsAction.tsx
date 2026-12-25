import {
  AI_NOT_CONFIGURED,
  AI_SETTINGS_PATH,
  OPEN_AI_SETTINGS_LABEL,
} from "@/api/aiNotConfigured";
import {
  BILLING_PAGE,
  FREE_AI_LIMIT_REACHED,
  UPGRADE_LABEL,
  USE_OWN_AI_KEY_LABEL,
  openUpgrade,
} from "@/api/planRefusal";
import { sourceText, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

const LINK_CLASS =
  "inline-flex h-6 w-fit items-center rounded-md border bg-background px-2 text-xs font-medium text-foreground hover:bg-muted";

/** The way past a failure the organization fixes in settings: "Open AI
 *  settings" when it has not connected its own AI, and "Use your own AI key"
 *  or "Upgrade" when a Free organization used this month's AI. Renders
 *  nothing for any other code, so a failure view can pass its record's
 *  `error_code` unconditionally. */
export function AISettingsAction({
  errorCode,
  className,
}: {
  errorCode: string | null | undefined;
  className?: string;
}) {
  const { t: i18nT } = useI18n();
  if (errorCode === FREE_AI_LIMIT_REACHED) {
    return (
      <span
        className={cn("inline-flex flex-wrap items-center gap-2", className)}
      >
        <a
          href={AI_SETTINGS_PATH}
          data-testid="use-own-ai-key"
          className={LINK_CLASS}
        >
          {i18nT(sourceText(USE_OWN_AI_KEY_LABEL))}
        </a>
        <a
          href={BILLING_PAGE}
          onClick={(event) => {
            event.preventDefault();
            openUpgrade();
          }}
          data-testid="upgrade-plan"
          className={LINK_CLASS}
        >
          {i18nT(sourceText(UPGRADE_LABEL))}
        </a>
      </span>
    );
  }
  if (errorCode !== AI_NOT_CONFIGURED) return null;
  return (
    <a
      href={AI_SETTINGS_PATH}
      data-testid="open-ai-settings"
      className={cn(LINK_CLASS, className)}
    >
      {i18nT(sourceText(OPEN_AI_SETTINGS_LABEL))}
    </a>
  );
}
