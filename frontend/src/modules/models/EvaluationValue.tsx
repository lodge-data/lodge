import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";

export function EvaluationValue({
  value,
  time = false,
  onSeek,
}: {
  value: unknown;
  time?: boolean;
  onSeek?: (seconds: number) => void;
}) {
  const { t } = useI18n();
  const decoded = value;
  if (decoded == null)
    return <span className="text-muted-foreground">{t("Not recorded")}</span>;
  if (Array.isArray(decoded)) {
    return decoded.length ? (
      <ol className="list-inside list-decimal space-y-1">
        {decoded.map((item, index) => (
          <li key={index}>
            <EvaluationValue value={item} time={time} onSeek={onSeek} />
          </li>
        ))}
      </ol>
    ) : (
      <span>{t("None")}</span>
    );
  }
  if (typeof decoded === "object") {
    return (
      <dl className="space-y-1">
        {Object.entries(decoded).map(([key, item]) => (
          <div key={key}>
            <dt className="text-muted-foreground">{key}</dt>
            <dd className="pl-2">
              <EvaluationValue value={item} />
            </dd>
          </div>
        ))}
      </dl>
    );
  }
  if (
    time &&
    typeof decoded === "number" &&
    decoded >= 0 &&
    Number.isFinite(decoded) &&
    onSeek
  ) {
    return (
      <Button
        variant="link"
        size="sm"
        className="h-auto p-0 text-xs"
        onClick={() => onSeek(decoded)}
        aria-label={t("Seek to {value0} seconds", { value0: String(decoded) })}
      >
        {String(decoded)} s
      </Button>
    );
  }
  return (
    <span className="whitespace-pre-wrap break-words">{String(decoded)}</span>
  );
}
