import { Pill } from "@/components/ui/pill";
import { localizeText, useI18n } from "@/lib/i18n";
import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import { writeActionText } from "@/modules/connections/connectorWriteActionLabels";

import type { WritebackSend } from "./types";

/** What this app's actions send to other apps, which is not an edit to a field. */
export function SendList({ sends }: { sends: WritebackSend[] }) {
  const { t: i18nT } = useI18n();
  return (
    <section className="space-y-2">
      <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
        {i18nT("Also sends to")}
      </h3>
      <ul
        className="divide-y rounded-xl border"
        aria-label={i18nT("Also sends to")}
      >
        {sends.map((send) => {
          const text = writeActionText(send.action);
          return (
            <li
              key={send.operation}
              className="flex items-center gap-3 px-3 py-2.5"
            >
              <ConnectorLogo connectorType={send.kind} size={20} />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium">
                  {send.connection_name}
                </span>
                <span className="block text-xs text-muted-foreground">
                  {text ? localizeText(text) : send.label}
                </span>
                {send.problem ? (
                  <span className="block text-xs text-amber-700 dark:text-amber-400">
                    {send.problem}
                  </span>
                ) : null}
              </span>
              <Pill tone={send.problem ? "warn" : "good"}>
                {send.problem ? i18nT("Not sending") : i18nT("Sends")}
              </Pill>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
