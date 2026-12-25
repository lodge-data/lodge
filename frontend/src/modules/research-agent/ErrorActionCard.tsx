import { useEffect, useRef, useState } from "react";
import {
  IconAlertTriangle,
  IconCheck,
  IconCopy,
  IconPlayerStop,
  IconRefresh,
} from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  copyableStreamErrorText,
  startRetryCountdown,
  STREAM_ERROR_AUTO_RETRY_SECONDS,
  STREAM_ERROR_TITLES,
  type StreamErrorKind,
} from "./streamErrorModel";
import { useI18n } from "@/lib/i18n";
import { hasSettingsFix } from "@/api/planRefusal";
import { AISettingsAction } from "@/components/AISettingsAction";

/** Structured action card for stream-level agent errors. The agent's
 *  partial progress (text + activity groups) stays rendered above —
 *  this card only replaces the old inert `**Error:**` markdown tail.
 *
 *  Rate-limit errors from the live stream arm a cancellable auto-retry
 *  countdown that resubmits the same user message through the existing
 *  Retry replay pipeline. Every other kind gets a one-click Retry.
 *  Errors loaded from history never auto-retry (`autoRetry` false). */
export function ErrorActionCard({
  message,
  detail,
  kind,
  autoRetry,
  canRetry,
  onRetry,
}: {
  message: string;
  detail: string | null;
  kind: StreamErrorKind;
  autoRetry: boolean;
  canRetry: boolean;
  onRetry?: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [remaining, setRemaining] = useState(STREAM_ERROR_AUTO_RETRY_SECONDS);
  const [cancelled, setCancelled] = useState(false);
  const [copied, setCopied] = useState(false);
  const firedRef = useRef(false);
  // Latest-callback ref so the countdown (whose effect only depends on
  // `armed`) always fires the current retry pipeline.
  const onRetryRef = useRef(onRetry);
  useEffect(() => {
    onRetryRef.current = onRetry;
  }, [onRetry]);

  // The countdown only runs once retry is actually possible (the
  // stream has fully closed) and stops if another run starts, the
  // user cancels, or it has already fired.
  const armed = autoRetry && !cancelled && canRetry && !!onRetry;

  useEffect(() => {
    if (!armed || firedRef.current) return;
    const countdown = startRetryCountdown({
      seconds: STREAM_ERROR_AUTO_RETRY_SECONDS,
      onTick: setRemaining,
      onFire: () => {
        if (firedRef.current) return;
        firedRef.current = true;
        onRetryRef.current?.();
      },
    });
    return () => countdown.cancel();
  }, [armed]);

  const handleCopyDetails = async () => {
    const text = copyableStreamErrorText(
      STREAM_ERROR_TITLES[kind],
      message,
      detail,
    );
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1400);
    } catch {
      toast.error(i18nT("Copy failed"));
    }
  };

  return (
    <div
      role="alert"
      data-error-kind={kind}
      className="rounded-xl border border-destructive/30 bg-destructive/[0.04] p-3"
    >
      <div className="flex items-start gap-2">
        <IconAlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground">
            {i18nT(STREAM_ERROR_TITLES[kind])}
          </p>
          <p className="mt-0.5 text-sm text-muted-foreground">{message}</p>
          {detail && (
            <details className="mt-1.5">
              <summary className="cursor-pointer select-none text-xs text-muted-foreground/70 hover:text-muted-foreground">
                {i18nT("Technical details")}
              </summary>
              <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-words rounded bg-muted/50 p-2 text-caption leading-snug text-muted-foreground">
                {detail}
              </pre>
            </details>
          )}
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {armed ? (
              <>
                <span className="inline-flex items-center gap-1.5 text-xs font-medium tabular-nums text-foreground">
                  <IconRefresh className="h-3.5 w-3.5 animate-spin [animation-duration:3s]" />
                  {i18nT("Retrying in {value0}s", { value0: remaining })}
                </span>
                <Button
                  type="button"
                  variant="outline"
                  size="xs"
                  onClick={() => setCancelled(true)}
                >
                  <IconPlayerStop className="h-3 w-3" />
                  {i18nRich("Cancel")}
                </Button>
              </>
            ) : hasSettingsFix(kind) ? (
              <AISettingsAction errorCode={kind} />
            ) : (
              onRetry && (
                <Button
                  type="button"
                  variant="outline"
                  size="xs"
                  disabled={!canRetry}
                  onClick={() => {
                    firedRef.current = true;
                    onRetry();
                  }}
                >
                  <IconRefresh className="h-3 w-3" />
                  {i18nRich("Retry")}
                </Button>
              )
            )}
            <Button
              type="button"
              variant="ghost"
              size="xs"
              onClick={() => void handleCopyDetails()}
            >
              {copied ? (
                <IconCheck className="h-3 w-3" />
              ) : (
                <IconCopy className="h-3 w-3" />
              )}
              {copied ? i18nT("Copied") : i18nT("Copy details")}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
