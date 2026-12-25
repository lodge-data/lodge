import { useI18n } from "@/lib/i18n";
import type { SMSFundingPolicy } from "./TenantSMSFundingWalkthrough";

export function TenantSMSFundingSummary({
  funding,
  onConfigure,
}: {
  funding: SMSFundingPolicy | null | undefined;
  onConfigure: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
      <span>
        {funding
          ? i18nT("Lodge texting: {amount} USD/month included", {
              amount: funding.included_monthly_usd,
            })
          : i18nT("Lodge texting is off")}
      </span>
      <button
        type="button"
        className="rounded border border-border px-2 py-1"
        onClick={onConfigure}
      >
        {funding ? i18nT("Change Lodge texting") : i18nT("Set up Lodge texting")}
      </button>
    </div>
  );
}
