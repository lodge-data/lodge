import { getActiveLocale, useI18n } from "@/lib/i18n";

export interface FundingUsage {
  included_usd: number;
  consumed_usd: number;
  pending_usd: number;
  remaining_usd: number;
  customer_usd: number;
  customer_pending_usd: number;
  next_payer: string;
}

export function TenantFundingUsage({ value }: { value: FundingUsage }) {
  const { t } = useI18n();
  const money = (amount: number) =>
    new Intl.NumberFormat(getActiveLocale(), {
      style: "currency",
      currency: "USD",
      maximumFractionDigits: 6,
    }).format(amount);
  return (
    <section
      aria-label={t("AI funding")}
      className="mb-3 border-b border-border pb-3"
    >
      <p className="mb-2 text-sm font-medium">
        {t("Included-model requests")}:{" "}
        {t(
          value.next_payer === "lodge"
            ? "Lodge-funded"
            : value.next_payer === "customer"
              ? "Tenant API credentials"
              : "Paused",
        )}
      </p>
      <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 text-sm">
        {(
          [
            ["Included this month", value.included_usd],
            ["Lodge-funded usage", value.consumed_usd],
            ["Pending Lodge-funded spend", value.pending_usd],
            ["Available allowance", value.remaining_usd],
            ["Customer-funded usage", value.customer_usd],
            ["Pending customer-funded spend", value.customer_pending_usd],
          ] as const
        ).map(([label, amount]) => (
          <div key={label} className="contents">
            <dt>{t(label)}</dt>
            <dd className="text-right tabular-nums">{money(amount)}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
