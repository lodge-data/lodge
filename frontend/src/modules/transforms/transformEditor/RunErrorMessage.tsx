import type { ReactNode } from "react";
import { useI18n } from "@/lib/i18n";

// Pattern matches the exact string raised by
// `MaterializationBlockedByQualityError` in
// backend/modules/lineage/service.py — currently the only path that
// blocks a transform run on upstream rule failures. The
// backend unit test `test_block_message_uses_documented_prefix`
// pins the prefix + a sample rule name; if a future refactor
// changes the wording the test trips, preventing this UI from
// silently degrading to the generic banner.
const QUALITY_BLOCK_PREFIX = "required upstream quality rules are not passing:";

interface ParsedQualityBlock {
  ruleNames: string[];
  extraCount: number;
}

function parseQualityBlock(message: string): ParsedQualityBlock | null {
  if (!message.startsWith(QUALITY_BLOCK_PREFIX)) return null;
  const rest = message.slice(QUALITY_BLOCK_PREFIX.length).trim();
  // Strip the optional ` and N more` suffix from the END only, then
  // treat the remainder as the comma-separated names list. A two-
  // group regex with a lazy prefix would mis-parse a rule literally
  // named "foo and 5 more" because backtracking lets the suffix
  // consume the tail of the name. Tail-only stripping anchors on
  // the literal end-of-string so admin-controlled names can't break
  // the parser even if they contain the suffix substring.
  const tailMatch = rest.match(/ and (\d+) more$/);
  const namesRaw = tailMatch
    ? rest.slice(0, rest.length - tailMatch[0].length)
    : rest;
  const extraCount = tailMatch ? parseInt(tailMatch[1], 10) : 0;
  const ruleNames = namesRaw
    .split(",")
    .map((name) => name.trim())
    .filter((name) => name.length > 0);
  return { ruleNames, extraCount };
}

export function RunErrorMessage({ message }: { message: string }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const block = parseQualityBlock(message);
  if (block) {
    return (
      <div
        className="border-destructive/40 bg-destructive/10 text-destructive rounded-md border p-3 text-sm"
        data-testid="run-error-quality-block"
      >
        <div className="font-semibold">
          {i18nT("Blocked by failing upstream quality rules")}
        </div>
        <p className="mt-1 text-label">
          {i18nT(
            "This transform won't materialize until every required upstream rule passes. Fix the rules below or mark them non-required from {value0}",
            { value0: " " },
          )}
          <a
            href="/admin/quality-rules"
            className="underline hover:text-foreground"
          >
            {i18nT("Quality Rules")}
          </a>
          .
        </p>
        <ul className="mt-2 space-y-0.5 text-label">
          {block.ruleNames.map((name) => (
            <li key={name} className="flex items-baseline gap-1.5">
              <span aria-hidden>·</span>
              <span className="font-mono">{name}</span>
            </li>
          ))}
          {block.extraCount > 0 && (
            <li className="text-muted-foreground text-caption">
              {i18nRich("and {value0} more", { value0: block.extraCount })}
            </li>
          )}
        </ul>
      </div>
    );
  }
  return (
    <StatusMessage tone="error" testId="run-error">
      {message}
    </StatusMessage>
  );
}

export function StatusMessage({
  tone,
  testId,
  children,
}: {
  tone: "success" | "error";
  testId: string;
  children: ReactNode;
}) {
  return (
    <div
      className={
        tone === "success"
          ? "flex flex-wrap items-center gap-2 rounded-md border border-emerald-500/40 bg-emerald-500/10 p-3 text-sm"
          : "border-destructive/40 bg-destructive/10 text-destructive rounded-md border p-3 text-sm"
      }
      data-testid={testId}
    >
      {children}
    </div>
  );
}
