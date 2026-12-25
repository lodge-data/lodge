import { useI18n } from "@/lib/i18n";

export function QuotaInput({
  value,
  setValue,
  testid,
}: {
  value: number | null;
  setValue: (next: number | null) => void;
  testid: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <input
      type="number"
      min={0}
      // ``""`` for null means "unlimited"; let the user clear back to
      // unlimited by emptying the input rather than typing a sentinel.
      value={value === null ? "" : value}
      onChange={(e) => {
        const raw = e.target.value;
        if (raw === "") {
          setValue(null);
          return;
        }
        const n = Number(raw);
        // Number("abc") → NaN. Reject NaN AND negatives at the input
        // boundary so the eventual PUT carries clean values; backend
        // re-validates regardless.
        if (!Number.isFinite(n) || n < 0) return;
        setValue(Math.floor(n));
      }}
      placeholder={i18nT("unlimited")}
      data-testid={testid}
      className="w-32 rounded border border-border bg-background px-2 py-1 text-sm outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
    />
  );
}
