import {
  IconArrowLeft,
  IconChevronRight,
  IconExternalLink,
  IconLock,
} from "@tabler/icons-react";

import { useMemo } from "react";

import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { useI18n } from "@/lib/i18n";
import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";
import { SourceWritebackPanel } from "@/modules/tabular-ontology/MappingSourceWritebackControl";

import { FieldRow, type FieldActions } from "./FieldRow";
import { fieldsByPlace, isVisible } from "./model";
import type { WritebackField, WritebackSource } from "./types";

function SourceIcon({
  source,
  size = 20,
}: {
  source: WritebackSource;
  size?: number;
}) {
  return isVisible(source) ? (
    <ConnectorLogo connectorType={source.kind} size={size} />
  ) : (
    <IconLock size={size} aria-hidden className="text-muted-foreground" />
  );
}

function SourceStatus({ source }: { source: WritebackSource }) {
  const { t: i18nT } = useI18n();
  const count = (status: WritebackField["status"]) =>
    new Set(source.fields.filter((f) => f.status === status).map((f) => f.key))
      .size;
  const blocked = count("blocked");
  const writes = count("writes");
  const readOnly = count("read_only");
  const waiting = source.waiting_edits ?? 0;
  if (blocked)
    return (
      <span className="flex flex-wrap items-center gap-1">
        <Pill tone="warn">
          {i18nT(
            "{count, plural, one {# won’t write back} other {# won’t write back}}",
            {
              count: blocked,
            },
          )}
        </Pill>
        {waiting ? (
          <Pill tone="neutral">
            {i18nT(
              "{count, plural, one {# edit waiting} other {# edits waiting}}",
              { count: waiting },
            )}
          </Pill>
        ) : null}
      </span>
    );
  if (writes && readOnly)
    return (
      <Pill tone="good">
        {i18nT(
          "{count, plural, one {# writes back} other {# write back}}, {value0} read-only",
          {
            count: writes,
            value0: readOnly,
          },
        )}
      </Pill>
    );
  if (writes) return <Pill tone="good">{i18nT("All write back")}</Pill>;
  return (
    <Pill tone="neutral">
      {isVisible(source) ? i18nT("Read-only") : i18nT("Unavailable")}
    </Pill>
  );
}

/** Every source, one row each, with what needs fixing there. */
export function SourceList({
  sources,
  onOpen,
}: {
  sources: WritebackSource[];
  onOpen: (source: WritebackSource) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <ul className="divide-y rounded-xl border" aria-label={i18nT("Sources")}>
      {sources.map((source) => (
        <li key={source.key}>
          <button
            type="button"
            onClick={() => onOpen(source)}
            className="flex w-full items-center gap-3 px-3 py-2.5 text-left hover:bg-surface-hover"
          >
            <SourceIcon source={source} />
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-medium">
                {source.name}
              </span>
              <span className="block text-xs text-muted-foreground">
                {i18nT(
                  "{count, plural, one {# field this app edits} other {# fields this app edits}}",
                  {
                    count: new Set(source.fields.map((f) => f.key)).size,
                  },
                )}
              </span>
            </span>
            <SourceStatus source={source} />
            <IconChevronRight
              size={16}
              aria-hidden
              className="shrink-0 text-muted-foreground"
            />
          </button>
        </li>
      ))}
    </ul>
  );
}

function BackButton({ label, onBack }: { label: string; onBack: () => void }) {
  return (
    <button
      type="button"
      onClick={onBack}
      ref={(button) => button?.focus({ preventScroll: true })}
      className="flex items-center gap-1.5 text-sm font-medium text-muted-foreground hover:text-foreground"
    >
      <IconArrowLeft size={16} aria-hidden />
      {label}
    </button>
  );
}

function SourceHeader({ source }: { source: WritebackSource }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex items-center gap-3">
      <span className="grid size-10 shrink-0 place-items-center rounded-lg border bg-background">
        <SourceIcon source={source} size={24} />
      </span>
      <div className="min-w-0 flex-1">
        <h3 className="truncate text-base font-semibold">{source.name}</h3>
        <SourceStatus source={source} />
      </div>
      {source.url ? (
        <Button asChild size="sm" variant="outline">
          <a href={source.url} target="_blank" rel="noopener noreferrer">
            {i18nT("Open")}
            <IconExternalLink aria-hidden />
          </a>
        </Button>
      ) : null}
    </div>
  );
}

/** One source: every field the app edits from it and the fix for each. */
export function SourceDetail({
  source,
  actions,
  onBack,
}: {
  source: WritebackSource;
  actions: FieldActions;
  onBack: () => void;
}) {
  const { t: i18nT } = useI18n();
  const waiting = source.waiting_edits ?? 0;
  const groups = useMemo(() => fieldsByPlace(source), [source]);
  return (
    <div className="space-y-3">
      <BackButton label={i18nT("All sources")} onBack={onBack} />
      <SourceHeader source={source} />
      {waiting > 0 ? (
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "{count, plural, one {# edit is saved in Lodge and waiting. It reaches this source once Lodge may edit it.} other {# edits are saved in Lodge and waiting. They reach this source once Lodge may edit it.}}",
            { count: waiting },
          )}
        </p>
      ) : null}
      {groups.map((group) => (
        <section key={group.place ?? ""} className="space-y-1.5">
          <h4 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
            {group.place === null
              ? i18nT("Not written to a column")
              : source.kind === "google_drive"
                ? i18nT("Tab: {value0}", { value0: group.place })
                : group.place}
          </h4>
          <ul className="divide-y rounded-xl border">
            {group.fields.map((field) => (
              <FieldRow
                key={field.key}
                field={field}
                source={source}
                actions={actions}
                place={group.place ?? undefined}
              />
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

/** The write-back settings of one field, saved without leaving the review. */
export function FieldFix({
  source,
  field,
  onBack,
  onSaved,
}: {
  source: WritebackSource;
  field: WritebackField;
  onBack: () => void;
  onSaved: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="space-y-3">
      <BackButton label={source.name} onBack={onBack} />
      <div>
        <h3 className="text-base font-semibold">
          {i18nT("{value0} in {value1}", {
            value0: field.label,
            value1: source.name,
          })}
        </h3>
        {field.problems.map((problem) => (
          <p
            key={problem.fix + problem.reason}
            className="text-sm text-muted-foreground"
          >
            {problem.reason}
          </p>
        ))}
      </div>
      <SourceWritebackPanel
        mappingId={field.mapping_id}
        datatableId=""
        onlyProperty={field.property}
        onSaved={onSaved}
      />
    </div>
  );
}
