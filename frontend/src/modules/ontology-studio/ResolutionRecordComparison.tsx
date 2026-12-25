import { useI18n } from "@/lib/i18n";
import { snapshotName } from "@/modules/admin/entityResolutionTypes";
import { displayValue, flattenFacts, humanizePath } from "./resolutionFacts";

/** One side of a proposed match: the recorded snapshot and the live profile. */
export type ComparedRecord = {
  side: string;
  entityId: string | null;
  snapshot: Record<string, unknown>;
  profile: Record<string, unknown> | null;
  profileError: string | null;
};

/**
 * The two records of a proposed match, compared field by field.
 *
 * A reviewer decides on the values people recognise: names, aliases and the
 * identifiers each source gave the record. Those come first, one row per
 * field with both sides next to each other, and rows whose values differ are
 * marked. Lodge's own bookkeeping (record ids, mention counts, the tables a
 * value was read from) and the full current profiles stay available under
 * Technical details instead of crowding the comparison.
 */
export function ResolutionRecordComparison({
  left,
  right,
  profilesLoading,
}: {
  left: ComparedRecord;
  right: ComparedRecord;
  profilesLoading: boolean;
}) {
  const { t: i18nT } = useI18n();
  const leftFacts = new Map(flattenFacts(left.snapshot));
  const rightFacts = new Map(flattenFacts(right.snapshot));
  const paths = [...new Set([...leftFacts.keys(), ...rightFacts.keys()])].sort(
    byReading,
  );
  const compared = paths.filter((path) => !isTechnical(path));
  const technical = paths.filter(isTechnical);

  return (
    <section className="min-w-0 overflow-hidden rounded-lg border border-border">
      <table className="w-full table-fixed border-collapse text-sm">
        <colgroup>
          <col className="w-48" />
          <col />
          <col />
        </colgroup>
        <thead>
          <tr className="border-b border-border bg-muted/50 text-left align-top">
            <th className="px-4 py-3 text-xs font-medium text-muted-foreground">
              {i18nT("Field")}
            </th>
            <RecordHeading record={left} />
            <RecordHeading record={right} />
          </tr>
        </thead>
        <tbody>
          {compared.length ? (
            compared.map((path) => {
              const leftValue = displayValue(leftFacts.get(path));
              const rightValue = displayValue(rightFacts.get(path));
              const differs = leftValue !== rightValue;
              return (
                <tr
                  key={path}
                  className={`border-b border-border last:border-b-0 align-top ${differs ? "bg-chart-3/10" : ""}`}
                >
                  <th className="px-4 py-2.5 text-left text-xs font-normal text-muted-foreground">
                    {fieldLabel(path)}
                    {differs ? (
                      <span className="sr-only">{i18nT(", differs")}</span>
                    ) : null}
                  </th>
                  <td className="break-words px-4 py-2.5">{leftValue}</td>
                  <td className="break-words px-4 py-2.5">{rightValue}</td>
                </tr>
              );
            })
          ) : (
            <tr>
              <td
                colSpan={3}
                className="px-4 py-4 text-xs text-muted-foreground"
              >
                {i18nT("No snapshot fields were recorded.")}
              </td>
            </tr>
          )}
        </tbody>
      </table>
      <details className="border-t border-border">
        <summary className="cursor-pointer px-4 py-2.5 text-xs font-medium text-muted-foreground hover:text-foreground">
          {i18nT("Technical details")}
        </summary>
        <div className="grid min-w-0 gap-4 px-4 pb-4 md:grid-cols-2">
          <TechnicalDetails
            record={left}
            facts={technical.map((path) => [path, leftFacts.get(path)])}
            profilesLoading={profilesLoading}
          />
          <TechnicalDetails
            record={right}
            facts={technical.map((path) => [path, rightFacts.get(path)])}
            profilesLoading={profilesLoading}
          />
        </div>
      </details>
    </section>
  );
}

function RecordHeading({ record }: { record: ComparedRecord }) {
  return (
    <th className="px-4 py-3 font-normal">
      <div className="text-xs font-medium text-muted-foreground">
        {record.side}
      </div>
      <div className="mt-0.5 break-words text-base font-semibold text-foreground">
        {snapshotName(record.snapshot)}
      </div>
    </th>
  );
}

function TechnicalDetails({
  record,
  facts,
  profilesLoading,
}: {
  record: ComparedRecord;
  facts: Array<[string, unknown]>;
  profilesLoading: boolean;
}) {
  const { t: i18nT } = useI18n();
  const profileFacts = flattenFacts(record.profile);
  return (
    <div className="min-w-0">
      <h4 className="text-xs font-medium text-muted-foreground">
        {record.side}
      </h4>
      <p className="mt-1 break-all font-mono text-xs text-muted-foreground">
        {record.entityId ?? i18nT("No entity ID")}
      </p>
      <FactList facts={facts} />
      <h5 className="mt-3 text-xs font-medium text-muted-foreground">
        {i18nT("Current full profile")}
      </h5>
      {profilesLoading ? (
        <p className="mt-1 text-xs text-muted-foreground">
          {i18nT("Loading properties, sources, relationships, and facets…")}
        </p>
      ) : record.profileError ? (
        <p className="mt-1 text-xs text-destructive">
          {i18nT(
            "Current profile unavailable: {error}. The recorded decision snapshot is shown above.",
            { error: record.profileError },
          )}
        </p>
      ) : profileFacts.length ? (
        <FactList facts={profileFacts} />
      ) : (
        <p className="mt-1 text-xs text-muted-foreground">
          {i18nT("No current profile fields were returned.")}
        </p>
      )}
    </div>
  );
}

function FactList({ facts }: { facts: Array<[string, unknown]> }) {
  return (
    <dl className="mt-1 divide-y divide-border text-xs">
      {facts.map(([label, value]) => (
        <div
          key={label}
          className="grid grid-cols-[minmax(0,10rem)_minmax(0,1fr)] gap-3 py-1.5"
        >
          <dt className="text-muted-foreground">{humanizePath(label)}</dt>
          <dd className="min-w-0 break-words">{displayValue(value)}</dd>
        </div>
      ))}
    </dl>
  );
}

// Lodge's bookkeeping about a record rather than facts about the thing it
// describes: its ids, references to the rows and tables it came from, and
// how many times it was mentioned. A record's own properties are always facts,
// so a source's identifiers (a customer_id, a tax_id) stay in the comparison.
function isTechnical(path: string): boolean {
  const parts = path.split(".");
  if (parts[0] === "properties") return false;
  const last = parts[parts.length - 1];
  return (
    last === "id" ||
    last.endsWith("_id") ||
    last.endsWith("_ids") ||
    last === "mention_count" ||
    parts.includes("tabular")
  );
}

// Names first, then everything else in reading order.
const LEADING = ["canonical_name", "aliases", "entity_type"];
function byReading(left: string, right: string): number {
  const rank = (path: string) => {
    const index = LEADING.findIndex(
      (key) => path === key || path.startsWith(`${key} `),
    );
    return index === -1 ? LEADING.length : index;
  };
  return rank(left) - rank(right) || left.localeCompare(right);
}

// A record's own values sit under ``properties``; the label leaves that out.
function fieldLabel(path: string): string {
  return humanizePath(path.replace(/^properties\./, ""));
}
