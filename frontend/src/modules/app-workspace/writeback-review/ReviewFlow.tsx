import {
  IconApps,
  IconArrowLeft,
  IconArrowRight,
  IconLinkOff,
} from "@tabler/icons-react";
import type { ReactNode } from "react";

import { useI18n } from "@/lib/i18n";
import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";

import { isVisible, type ReviewSummary } from "./model";
import type { WritebackSource } from "./types";

function Node({ icon, label }: { icon: ReactNode; label: string }) {
  return (
    <div className="flex min-w-0 flex-col items-center gap-1 text-center">
      <span className="grid size-9 place-items-center rounded-lg border bg-background">
        {icon}
      </span>
      <span className="w-full text-xs font-medium leading-tight">{label}</span>
    </div>
  );
}

function Link({
  state,
  label,
}: {
  state: "broken" | "writes" | "read_only";
  label: string;
}) {
  if (state === "read_only")
    return (
      <div className="flex min-w-0 flex-col items-center gap-0.5 text-muted-foreground">
        <span className="flex w-full items-center">
          <span className="flex-1 border-t-2 border-border" />
          <IconArrowRight size={14} aria-hidden className="shrink-0" />
        </span>
        <span className="text-center text-[11px] font-medium leading-tight">
          {label}
        </span>
      </div>
    );
  const broken = state === "broken";
  const tone = broken
    ? "text-amber-700 dark:text-amber-400"
    : "text-emerald-700 dark:text-emerald-400";
  return (
    <div className={`flex min-w-0 flex-col items-center gap-0.5 ${tone}`}>
      <span className="flex w-full items-center">
        <IconArrowLeft size={14} aria-hidden className="shrink-0" />
        <span
          className={`flex-1 border-t-2 ${broken ? "border-dashed border-amber-500" : "border-emerald-500"}`}
        />
        {broken ? (
          <IconLinkOff size={16} aria-hidden className="mx-0.5 shrink-0" />
        ) : null}
        {broken ? (
          <span className="flex-1 border-t-2 border-dashed border-amber-500" />
        ) : null}
      </span>
      <span className="text-center text-[11px] font-medium leading-tight">
        {label}
      </span>
    </div>
  );
}

/**
 * Where data comes from and where an edit goes back: the sources sync into
 * Lodge, the app reads Lodge, and an edit in the app travels back. A broken
 * return arrow marks the sources edits do not reach.
 */
export function ReviewFlow({
  sources,
  summary,
}: {
  sources: WritebackSource[];
  summary: ReviewSummary;
}) {
  const { t: i18nT } = useI18n();
  const external = sources.filter(isVisible);
  const kinds = [...new Set(external.map((source) => source.kind))].slice(0, 3);
  const broken = summary.blockedFields > 0;
  const readOnlyOnly =
    !broken && summary.fields === 0 && summary.readOnlyFields > 0;
  return (
    <figure
      aria-label={i18nT("How edits travel from this app back to its sources")}
      className="grid grid-cols-[minmax(0,1fr)_minmax(3.5rem,1fr)_minmax(0,1fr)_minmax(3.5rem,1fr)_minmax(0,1fr)] items-start gap-1 rounded-xl border bg-surface-sunken px-2 py-3"
    >
      <Node
        icon={
          <span className="flex -space-x-1.5">
            {kinds.length ? (
              kinds.map((kind) => (
                <ConnectorLogo key={kind} connectorType={kind} size={18} />
              ))
            ) : (
              <ConnectorLogo connectorType="" size={18} />
            )}
          </span>
        }
        label={i18nT("{count, plural, one {# source} other {# sources}}", {
          count: summary.sources,
        })}
      />
      <Link
        state={broken ? "broken" : readOnlyOnly ? "read_only" : "writes"}
        label={
          broken
            ? i18nT(
                "{count, plural, one {# field doesn’t write back} other {# fields don’t write back}}",
                {
                  count: summary.blockedFields,
                },
              )
            : readOnlyOnly
              ? i18nT("Read-only")
              : i18nT("Edits write back")
        }
      />
      <Node
        icon={<img src="/favicon-32x32.png" alt="" width={20} height={20} />}
        label={i18nT("Lodge")}
      />
      <div className="flex min-w-0 flex-col items-center gap-0.5 text-muted-foreground">
        <span className="flex w-full items-center">
          <IconArrowLeft size={14} aria-hidden className="shrink-0" />
          <span className="flex-1 border-t-2 border-border" />
          <IconArrowRight size={14} aria-hidden className="shrink-0" />
        </span>
        <span className="text-center text-[11px] font-medium leading-tight">
          {i18nT("Reads and edits")}
        </span>
      </div>
      <Node
        icon={<IconApps size={20} aria-hidden />}
        label={i18nT("This app")}
      />
    </figure>
  );
}
