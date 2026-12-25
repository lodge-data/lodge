import { IconExternalLink } from "@tabler/icons-react";
import type { ConnectorSetupGuide } from "@/api/types";
import { useI18n } from "@/lib/i18n";

/** The provider's numbered checklist, written for someone who has never
 *  opened its admin pages. Every connector supplies its own through
 *  `setup_guide` on its spec; nothing here is provider-specific. */
export function SetupGuide({ guide }: { guide: ConnectorSetupGuide }) {
  const { t: i18nT } = useI18n();
  return (
    <section
      className="min-w-0 space-y-2 rounded-lg border border-border bg-surface-raised p-3 text-body [overflow-wrap:anywhere]"
      aria-label={i18nT("How to connect")}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-medium">{i18nT("How to connect")}</h3>
        {guide.console_url && guide.console_label ? (
          <a
            href={guide.console_url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-primary hover:underline"
          >
            {guide.console_label}
            <IconExternalLink className="h-3 w-3" aria-hidden />
          </a>
        ) : null}
      </div>
      <ol className="list-decimal space-y-1.5 pl-5">
        {guide.steps.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
    </section>
  );
}
