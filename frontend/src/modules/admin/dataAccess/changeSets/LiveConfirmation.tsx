import { useCallback, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { ErrorNote } from "@/components/ui/section";
import { defineSourceText as i18nT } from "@/lib/i18n";
import type { AccessContext } from "../api";
import type { LiveSummary } from "./api";
import {
  confirmationSentence,
  groupOf,
  liveSentence,
  stillUpdating,
} from "./sentences";
import { useLiveRead } from "./useLiveRead";

function Differences({ result }: { result: LiveSummary }) {
  const lines = result.people.flatMap((person) =>
    Object.entries(person.groups)
      .filter(([, counts]) => counts.matches_preview === false)
      .map(([key, counts]) => ({
        id: `${person.ref}:${key}`,
        text: i18nT("{now} The preview said {expected}.", {
          now: liveSentence(
            person.name,
            counts.count,
            counts.total,
            groupOf(result.groups, key),
          ),
          expected: counts.preview_count ?? 0,
        }),
      })),
  );
  if (lines.length === 0) return null;
  return (
    <ul className="flex flex-col gap-0.5 text-xs">
      {lines.map((line) => (
        <li key={line.id} className="break-words">
          {line.text}
        </li>
      ))}
    </ul>
  );
}

const RECHECK_LIMIT = 15;
// 5s, 10s, 20s, then every 30s: about six minutes before asking for a manual check.
const recheckDelay = (attempt: number) =>
  Math.min(5_000 * 2 ** attempt, 30_000);

/**
 * After approval: read who can open what now and compare it with the preview.
 * While rules are still being applied the live counts are not final, so the
 * differences stay hidden and the check repeats on its own until it settles.
 */
export function LiveConfirmation({
  context,
  changeId,
}: {
  context: AccessContext;
  changeId: string;
}) {
  const { start, busy, error, result: read } = useLiveRead(context);
  const latest = read?.view === "summary" ? read : undefined;
  const [result, setResult] = useState<LiveSummary>();
  const [rechecks, setRechecks] = useState(0);
  const check = useCallback(
    () => void start({ view: "summary", change_set_id: changeId }),
    [start, changeId],
  );
  useEffect(() => {
    if (latest) setResult(latest);
  }, [latest]);
  const updating = result !== undefined && stillUpdating(result);
  const rechecking = updating && rechecks < RECHECK_LIMIT && !error;
  useEffect(() => {
    if (!latest || !stillUpdating(latest) || rechecks >= RECHECK_LIMIT) return;
    const timer = window.setTimeout(() => {
      setRechecks((count) => count + 1);
      check();
    }, recheckDelay(rechecks));
    return () => window.clearTimeout(timer);
  }, [latest, rechecks, check]);
  return (
    <div
      className="flex min-w-0 flex-col gap-1.5"
      data-testid="live-confirmation"
    >
      <div>
        <Button
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() => {
            setRechecks(0);
            check();
          }}
        >
          {busy ? i18nT("Checking live access") : i18nT("Confirm live access")}
        </Button>
      </div>
      {error ? <ErrorNote>{error}</ErrorNote> : null}
      {result ? (
        <>
          <p role="status" className="break-words text-sm font-medium">
            {confirmationSentence(result, rechecking)}
          </p>
          {updating ? null : <Differences result={result} />}
        </>
      ) : null}
    </div>
  );
}
