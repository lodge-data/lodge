import { useEffect, useState } from "react";
import { useI18n } from "@/lib/i18n";

/** Startup is possible after idle; deployment readiness does not prove a warm replica. */
export function ModelStartupNotice({
  m3 = false,
  startedAt,
}: {
  m3?: boolean;
  startedAt?: number;
}) {
  const { t } = useI18n();
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (startedAt === undefined) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(timer);
  }, [startedAt]);
  const elapsed = Math.max(0, Math.floor((now - (startedAt ?? now)) / 1_000));
  return (
    <p
      className="min-w-0 break-words text-xs text-muted-foreground"
      role={startedAt === undefined ? undefined : "status"}
    >
      {startedAt !== undefined ? (
        <span className="font-medium text-foreground" aria-live="off">
          {t("Waiting for model response · {minutes}m {seconds}s elapsed", {
            minutes: Math.floor(elapsed / 60),
            seconds: elapsed % 60,
          })}{" "}
        </span>
      ) : null}
      {m3
        ? t(
            "First use or use after idle may take around 10 minutes to prepare M3. Scoring starts once the model is ready.",
          )
        : t(
            "First use or use after idle may delay the response while the model starts.",
          )}
    </p>
  );
}
