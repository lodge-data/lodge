import { useI18n } from "@/lib/i18n";

export function TrailTimestamp({
  label,
  value,
}: {
  label: string;
  value: string | null | undefined;
}) {
  const { t: i18nT, formatDateTime } = useI18n();
  return (
    <span className="block text-xs text-muted-foreground">
      {label}
      {": "}
      {value ? (
        <time dateTime={value}>
          {formatDateTime(value, {
            year: "numeric",
            month: "short",
            day: "numeric",
            hour: "numeric",
            minute: "2-digit",
            second: "2-digit",
            timeZoneName: "short",
          })}
        </time>
      ) : (
        i18nT("Not recorded")
      )}
    </span>
  );
}
