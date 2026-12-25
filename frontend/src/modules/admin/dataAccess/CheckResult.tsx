import { defineSourceText as i18nT } from "@/lib/i18n";
import { IconCheck, IconX } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { dataTable } from "@/components/ui/data-list";
import { Pill } from "@/components/ui/pill";
import { Section } from "@/components/ui/section";

export interface Clause {
  type: string;
  dimension?: string;
  any_of?: string[];
  marking?: string;
  satisfied: boolean;
}
export interface Contribution {
  source: string | null;
  source_kind: string;
  allows: boolean;
  clauses: Clause[];
}
export interface Match {
  id: string;
  name: string;
  /** Record type, returned when searching for a record to link. */
  type?: string;
}
export interface Answer {
  decision: string;
  record?: { name?: string };
  classification_pending?: boolean;
  contributions?: Contribution[];
  held?: { key: string; source: string; whole_dimension: boolean }[];
  matches?: Match[];
  total?: number;
  offset?: number;
  properties?: { name: string; visible: boolean; rules: string[] }[];
}

const PAGE = 50;

/** Records whose name matched the search, one click to pick. */
export function CheckMatches({
  answer,
  onPick,
  onPage,
}: {
  answer: Answer;
  onPick: (record: Match) => void;
  onPage: (offset: number) => void;
}) {
  const offset = answer.offset ?? 0;
  const total = answer.total ?? 0;
  return (
    <div className="overflow-hidden rounded-lg border">
      <div className="max-h-80 overflow-y-auto">
        {answer.matches?.map((record) => (
          <button
            key={record.id}
            type="button"
            className="block w-full border-t px-4 py-2 text-left text-meta transition-colors first:border-t-0 hover:bg-surface-hover focus-visible:bg-muted/50 focus-visible:outline-none"
            onClick={() => onPick(record)}
          >
            {record.name || i18nT("Unnamed record")}
            {record.type && (
              <span className="ml-2 text-muted-foreground">{record.type}</span>
            )}
          </button>
        ))}
        {total === 0 && (
          <p className="px-4 py-6 text-center text-xs text-muted-foreground">
            {i18nT("No records match this name.")}
          </p>
        )}
      </div>
      {total > PAGE && (
        <div className="flex items-center gap-2 border-t bg-surface-sunken px-3 py-2 text-xs text-muted-foreground">
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={offset === 0}
            onClick={() => onPage(Math.max(0, offset - PAGE))}
          >
            {i18nT("Previous")}
          </Button>
          <span className="tabular-nums">
            {i18nT("{from} to {to} of {total}", {
              from: offset + 1,
              to: Math.min(total, offset + PAGE),
              total,
            })}
          </span>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={offset + PAGE >= total}
            onClick={() => onPage(offset + PAGE)}
          >
            {i18nT("Next")}
          </Button>
        </div>
      )}
    </div>
  );
}

function sourceLabel(source: Contribution) {
  if (source.source) return source.source;
  const labels: Record<string, string> = {
    folder: i18nT("Folder"),
    lineage: i18nT("Source restrictions"),
    relationship: i18nT("Related record"),
    history: i18nT("Saved history"),
    direct: i18nT("Direct restriction"),
  };
  return labels[source.source_kind] ?? i18nT("Access rule");
}

function clauseText(clause: Clause) {
  return clause.type === "marking"
    ? i18nT("Clearance: {marking}", { marking: clause.marking ?? "" })
    : i18nT("{dimension}: {keys}", {
        dimension: clause.dimension ?? "",
        keys: clause.any_of?.join(" or ") || i18nT("No matching keys"),
      });
}

function Verdict({
  answer,
  recordName,
}: {
  answer: Answer;
  recordName?: string;
}) {
  const allowed = answer.decision === "visible";
  const missing = answer.decision === "missing";
  const pending = !allowed && !missing && answer.classification_pending;
  const tone = allowed
    ? "good"
    : missing
      ? "neutral"
      : pending
        ? "warn"
        : "danger";
  const headline = allowed
    ? i18nT("Allowed")
    : missing
      ? i18nT("Unavailable")
      : pending
        ? i18nT("On hold")
        : i18nT("Not allowed");
  const sentence = allowed
    ? i18nT("This person can read this record.")
    : missing
      ? i18nT("This record is unavailable.")
      : pending
        ? i18nT("Access is held while its rules are being applied.")
        : i18nT("This person cannot read this record.");
  return (
    <div
      role="status"
      className={cn(
        "flex items-start gap-3 rounded-lg border px-4 py-4",
        tone === "good" && "border-emerald-500/30 bg-emerald-500/8",
        tone === "danger" && "border-destructive/30 bg-destructive/5",
        tone === "warn" && "border-amber-500/30 bg-amber-500/8",
        tone === "neutral" && "bg-muted/40",
      )}
    >
      <span
        className={cn(
          "mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-full",
          tone === "good" &&
            "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400",
          tone === "danger" && "bg-destructive/10 text-destructive",
          tone === "warn" &&
            "bg-amber-500/15 text-amber-700 dark:text-amber-400",
          tone === "neutral" && "bg-muted text-muted-foreground",
        )}
      >
        {allowed ? <IconCheck size={18} /> : <IconX size={18} />}
      </span>
      <div className="min-w-0">
        <p className="text-xl font-semibold leading-7 tracking-tight">
          {headline}
        </p>
        <p className="text-meta leading-5">
          <span className="font-medium">
            {answer.record?.name || recordName || i18nT("This record")}
          </span>
          <span className="text-muted-foreground"> {sentence}</span>
        </p>
      </div>
    </div>
  );
}

/** The verdict, then every deciding reason, then what the person holds. */
export function CheckVerdict({
  answer,
  recordName,
}: {
  answer: Answer;
  recordName?: string;
}) {
  const reasons = answer.contributions ?? [];
  return (
    <div className="grid gap-4">
      <Verdict answer={answer} recordName={recordName} />
      {reasons.length > 0 && (
        <Section
          flush
          title={i18nT("Why")}
          description={i18nT(
            "Each rule that applies to this record, and whether the person met it.",
          )}
        >
          {reasons.map((source, index) => (
            <div key={index} className="border-t first:border-t-0">
              <div className="flex items-center justify-between gap-2 bg-muted/30 px-4 py-2">
                <span className="text-meta font-medium">
                  {sourceLabel(source)}
                </span>
                <Pill tone={source.allows ? "good" : "danger"}>
                  {source.allows ? i18nT("Satisfied") : i18nT("Not satisfied")}
                </Pill>
              </div>
              <ul>
                {source.clauses.map((clause, clauseIndex) => (
                  <li
                    key={clauseIndex}
                    className="flex items-center gap-2 border-t px-4 py-2 text-meta"
                  >
                    <span
                      className={cn(
                        "shrink-0",
                        clause.satisfied
                          ? "text-emerald-600 dark:text-emerald-400"
                          : "text-destructive",
                      )}
                    >
                      {clause.satisfied ? (
                        <IconCheck size={14} />
                      ) : (
                        <IconX size={14} />
                      )}
                    </span>
                    <span className="min-w-0 flex-1">{clauseText(clause)}</span>
                    <span className="text-xs text-muted-foreground">
                      {clause.satisfied ? i18nT("Held") : i18nT("Missing")}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </Section>
      )}
      {answer.properties && answer.properties.length > 0 && (
        <Section
          flush
          title={i18nT("Protected fields")}
          description={i18nT("Fields on this record with their own rules.")}
        >
          <div className="max-h-64 overflow-y-auto">
            <table className={dataTable.root}>
              <thead className={dataTable.head}>
                <tr>
                  <th className={dataTable.th}>{i18nT("Field")}</th>
                  <th className={dataTable.th}>{i18nT("Shown")}</th>
                  <th className={dataTable.th}>{i18nT("Rules")}</th>
                </tr>
              </thead>
              <tbody>
                {answer.properties.map((property) => (
                  <tr key={property.name} className={dataTable.row}>
                    <td className={dataTable.td}>{property.name}</td>
                    <td className={dataTable.td}>
                      <Pill tone={property.visible ? "good" : "neutral"}>
                        {property.visible ? i18nT("Visible") : i18nT("Hidden")}
                      </Pill>
                    </td>
                    <td className={`${dataTable.td} text-muted-foreground`}>
                      {property.rules.join(", ")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Section>
      )}
      {answer.held && answer.held.length > 0 && (
        <Section
          flush
          title={i18nT("What this person holds")}
          description={i18nT(
            "Every key and clearance they have, and where it came from.",
          )}
        >
          <div className="max-h-64 overflow-y-auto">
            <table className={dataTable.root}>
              <thead className={dataTable.head}>
                <tr>
                  <th className={dataTable.th}>{i18nT("Key")}</th>
                  <th className={dataTable.th}>{i18nT("Given by")}</th>
                </tr>
              </thead>
              <tbody>
                {answer.held.map((held, index) => (
                  <tr key={index} className={dataTable.row}>
                    <td className={dataTable.td}>
                      {held.whole_dimension
                        ? i18nT("All {name}", { name: held.key })
                        : held.key}
                    </td>
                    <td className={`${dataTable.td} text-muted-foreground`}>
                      {held.source}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Section>
      )}
    </div>
  );
}
