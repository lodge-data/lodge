import { Link } from "react-router-dom";

import { Pill } from "@/components/ui/pill";
import { defineSourceText as i18nT } from "@/lib/i18n";
import type { CheckResult } from "./checksApi";
import { useCheckIdentity } from "./checkRecord";

/** A listed record's name, linked to open it, with the facts that tell it apart below. */
export function CheckRecordName({
  id,
  result,
  singular,
}: {
  id: string;
  result: CheckResult;
  singular: string;
}) {
  const identity = useCheckIdentity(id, result, singular);
  if (!identity)
    return (
      <span className="text-meta font-medium">
        {i18nT("A record you cannot see")}
      </span>
    );
  const nameClass =
    "min-w-0 break-words text-meta font-medium [overflow-wrap:anywhere]";
  return (
    <span className="flex min-w-0 flex-col gap-0.5">
      {identity.href ? (
        <Link
          to={identity.href}
          className={`${nameClass} text-foreground underline-offset-2 hover:underline`}
        >
          {identity.title}
        </Link>
      ) : (
        <span className={nameClass}>{identity.title}</span>
      )}
      {identity.details.length > 0 ? (
        <span className="text-label text-muted-foreground">
          {identity.details.join(" · ")}
        </span>
      ) : null}
      {identity.readable === false ? (
        <span className="text-label text-muted-foreground">
          {i18nT("You cannot open this record, so its details are hidden.")}
        </span>
      ) : null}
    </span>
  );
}

/** A listed record as a compact chip: its name, linked to open it, with its facts on hover. */
export function CheckRecordChip({
  id,
  result,
  singular,
}: {
  id: string;
  result: CheckResult;
  singular: string;
}) {
  const identity = useCheckIdentity(id, result, singular);
  if (!identity) return <Pill>{i18nT("A record you cannot see")}</Pill>;
  const hint = identity.details.join(" · ") || undefined;
  const label = (
    <Pill>
      <span title={hint}>
        {identity.title}
        {!identity.named && identity.details[0]
          ? i18nT(" ({detail})", { detail: identity.details[0] })
          : null}
      </span>
    </Pill>
  );
  return identity.href ? (
    <Link to={identity.href} className="hover:underline">
      {label}
    </Link>
  ) : (
    label
  );
}
