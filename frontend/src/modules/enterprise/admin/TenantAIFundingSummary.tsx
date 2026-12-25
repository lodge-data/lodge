import { useI18n } from "@/lib/i18n";
import type { AIFundingPolicy } from "./TenantResourceSettings";

export function TenantAIFundingSummary({
  funding,
  onConfigure,
  onInherit,
}: {
  funding: AIFundingPolicy | null;
  onConfigure: () => void;
  onInherit: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
      <span>
        {funding
          ? i18nT("{amount} USD/month included AI", {
              amount: funding.included_monthly_usd,
            })
          : i18nT("Deployment AI defaults")}
      </span>
      <div className="flex gap-2">
        {funding && (
          <button
            type="button"
            className="rounded border border-border px-2 py-1"
            onClick={onInherit}
          >
            {i18nT("Use deployment defaults")}
          </button>
        )}
        <button
          type="button"
          className="rounded border border-border px-2 py-1"
          onClick={onConfigure}
        >
          {i18nT("Configure included AI")}
        </button>
      </div>
    </div>
  );
}
