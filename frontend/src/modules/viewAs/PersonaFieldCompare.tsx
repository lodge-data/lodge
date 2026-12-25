import { dataTable } from "@/components/ui/data-list";
import { Pill } from "@/components/ui/pill";
import { defineSourceText as i18nT } from "@/lib/i18n";
import type { CompareResult } from "./api";

type Counts = { opened: number; readable: number };

function FieldCell({ counts }: { counts: Counts | undefined }) {
  if (!counts || counts.opened === 0)
    return (
      <span className="text-xs text-muted-foreground">
        {i18nT("Opens none")}
      </span>
    );
  const tone =
    counts.readable === counts.opened
      ? "good"
      : counts.readable === 0
        ? "neutral"
        : "warn";
  return (
    <Pill tone={tone}>
      {counts.readable === 0
        ? i18nT("Hidden on all {opened}", { opened: counts.opened })
        : i18nT("Reads {readable} of {opened}", counts)}
    </Pill>
  );
}

/** Per protected field: on the records each persona opens, how many it may read. */
export function PersonaFieldCompare({ result }: { result: CompareResult }) {
  const fields = result.fields ?? [];
  if (fields.length === 0) return null;
  const plural = new Map(
    result.groups.map((group) => [group.key, group.plural]),
  );
  return (
    <div className="mt-4 overflow-x-auto">
      <p className="mb-1 text-xs font-medium">{i18nT("Protected fields")}</p>
      <p className="mb-2 text-xs text-muted-foreground">
        {i18nT(
          "Of the records each persona opens that carry the field, how many show its value.",
        )}
      </p>
      <table
        className={dataTable.root}
        aria-label={i18nT("Protected fields each persona can read")}
      >
        <thead className={dataTable.head}>
          <tr>
            <th className={dataTable.th}>{i18nT("Field")}</th>
            {result.personas.map((persona) => (
              <th key={persona.id} className={dataTable.th}>
                {persona.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {fields.map((field, index) => (
            <tr
              key={`${field.group}:${field.name}`}
              className={dataTable.row}
              data-testid="persona-field"
            >
              <td className={dataTable.td}>
                <span className="font-medium">{field.name}</span>
                <span className="block text-xs text-muted-foreground">
                  {i18nT(
                    "{kind}, on {count, plural, one {# record} other {# records}}",
                    {
                      kind: plural.get(field.group) ?? field.group,
                      count: field.records,
                    },
                  )}
                </span>
              </td>
              {result.personas.map((persona) => (
                <td key={persona.id} className={`${dataTable.td} tabular-nums`}>
                  <FieldCell counts={persona.fields?.[index]} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
