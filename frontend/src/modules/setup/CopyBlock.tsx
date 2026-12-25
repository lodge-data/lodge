import { useState } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";

/** Monospace block with one copy button. Text wraps; nothing is cut off. */
export function CopyBlock({
  text,
  label,
}: {
  text: string;
  label: string;
}) {
  const { t: i18nT } = useI18n();
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setFailed(false);
    } catch {
      setCopied(false);
      setFailed(true);
    }
  }

  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <pre
        aria-label={label}
        className="m-0 min-w-0 overflow-auto whitespace-pre-wrap break-all rounded bg-muted px-2.5 py-2 font-mono text-caption leading-snug"
      >
        {text}
      </pre>
      <div className="flex items-center gap-2">
        <Button size="xs" variant="outline" onClick={() => void copy()}>
          {copied ? i18nT("Copied") : i18nT("Copy")}
        </Button>
        {failed ? (
          <span role="alert" className="text-xs text-destructive">
            {i18nT("Copy failed. Select the text and copy it by hand.")}
          </span>
        ) : null}
      </div>
    </div>
  );
}
