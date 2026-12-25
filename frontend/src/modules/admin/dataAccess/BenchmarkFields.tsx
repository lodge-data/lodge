import { SuggestedInput } from "./SuggestedInput";
import { useFieldSuggestions } from "./fieldSuggestions";
import { defineSourceText as i18nT } from "@/lib/i18n";
import type { ReactNode } from "react";
import {
  type AccessContext,
  type AccessKey,
  type Dimension,
  type Options,
} from "./api";
import { BenchmarkAudience } from "./BenchmarkAudience";
import type { BenchmarkDefinition } from "./benchmarkTypes";
import { PredicateEditor } from "./PredicateEditor";
import { ScalarValues } from "./ScalarValues";
import { SourcePicker } from "./SourcePicker";
import { dataTable } from "@/components/ui/data-list";
import { Field, fieldClass } from "@/components/ui/field";
import { RowRemoveAction } from "@/components/ui/row-actions";
import { AddButton, Section } from "@/components/ui/section";

function Labeled({
  label,
  help,
  children,
}: {
  label: string;
  help?: string;
  children: ReactNode;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <span className="text-xs font-medium">{label}</span>
      {children}
      {help && (
        <span className="text-caption leading-4 text-muted-foreground">
          {help}
        </span>
      )}
    </div>
  );
}

export function BenchmarkFields({
  context,
  options,
  value,
  onChange,
  dimensions,
  keys,
  sourceNames,
  rememberSource,
  nameField,
}: {
  context: AccessContext;
  options: Options;
  value: BenchmarkDefinition;
  onChange: (value: BenchmarkDefinition) => void;
  dimensions: Dimension[];
  keys: AccessKey[];
  sourceNames: Record<string, string>;
  rememberSource: (kind: string, id: string, name: string) => void;
  /** Name input shown first when the benchmark has no header to rename in. */
  nameField?: ReactNode;
}) {
  const fields = useFieldSuggestions();
  const privacy = value.privacy;
  const numberField = (
    label: string,
    help: string,
    key:
      | "min_distinct_units"
      | "max_contributions_per_unit"
      | "max_dominance"
      | "min_changed_units",
    min: number,
    step: number | "any" = 1,
    max?: number,
  ) => (
    <Field label={label} help={help}>
      <input
        className={fieldClass}
        type="number"
        name={key}
        required
        min={min}
        max={max}
        step={step}
        defaultValue={privacy[key]}
      />
    </Field>
  );
  const setConditions = (
    conditions: BenchmarkDefinition["cohort"]["conditions"],
  ) => onChange({ ...value, cohort: { ...value.cohort, conditions } });
  return (
    <>
      <Section
        title={i18nT("What it measures")}
        description={i18nT(
          "The number this benchmark calculates and the data it is calculated from.",
        )}
      >
        <div className="flex flex-col gap-5">
          {nameField}
          <div className="grid gap-4 sm:grid-cols-2">
            <Field
              label={i18nT("Calculation")}
              help={i18nT("How the measured values are combined.")}
            >
              <select
                className={fieldClass}
                value={value.metric.operation}
                onChange={(event) =>
                  onChange({
                    ...value,
                    metric: {
                      ...value.metric,
                      operation: event.target
                        .value as BenchmarkDefinition["metric"]["operation"],
                    },
                  })
                }
              >
                <option value="avg">{i18nT("Average")}</option>
                <option value="sum">{i18nT("Sum")}</option>
                <option value="count">{i18nT("Count")}</option>
                <option value="min">{i18nT("Minimum")}</option>
                <option value="max">{i18nT("Maximum")}</option>
              </select>
            </Field>
            {value.metric.operation !== "count" && (
              <Field
                label={i18nT("Measured property")}
                help={i18nT(
                  "The property whose values are combined, such as a score or a time.",
                )}
              >
                <SuggestedInput
                  className={fieldClass}
                  required
                  aria-label={i18nT("Measured property")}
                  value={value.metric.property ?? ""}
                  onValueChange={(next) =>
                    onChange({
                      ...value,
                      metric: { ...value.metric, property: next },
                    })
                  }
                />
              </Field>
            )}
            <Field
              label={i18nT("Individual identifier")}
              help={i18nT(
                "The property that tells individuals apart, such as an athlete or employee id. Privacy rules count individuals, not records.",
              )}
            >
              <SuggestedInput
                className={fieldClass}
                required
                aria-label={i18nT("Individual identifier")}
                value={value.protectedunit.property}
                onValueChange={(next) =>
                  onChange({
                    ...value,
                    protectedunit: {
                      ...value.protectedunit,
                      property: next,
                    },
                  })
                }
              />
            </Field>
            <Field
              label={i18nT("Refresh schedule")}
              help={i18nT("How often the result is recalculated.")}
            >
              <select
                className={fieldClass}
                value={value.refreshschedule ?? ""}
                onChange={(event) =>
                  onChange({
                    ...value,
                    refreshschedule: event.target.value || null,
                  })
                }
              >
                <option value="">{i18nT("Run manually")}</option>
                <option value="0 * * * *">{i18nT("Hourly")}</option>
                <option value="0 0 * * *">{i18nT("Daily")}</option>
                <option value="0 0 * * 1">{i18nT("Weekly")}</option>
                {value.refreshschedule &&
                  !["0 * * * *", "0 0 * * *", "0 0 * * 1"].includes(
                    value.refreshschedule,
                  ) && (
                    <option value={value.refreshschedule}>
                      {i18nT("Custom schedule: {schedule}", {
                        schedule: value.refreshschedule,
                      })}
                    </option>
                  )}
              </select>
            </Field>
          </div>
          <Labeled
            label={i18nT("Separate results by")}
            help={i18nT(
              "Optional. Properties that split the result into one number per group, such as team.",
            )}
          >
            <ScalarValues
              suggestions={fields.properties.map((item) => item.id)}
              label={i18nT("Grouping property")}
              textOnly
              values={value.group_by}
              onChange={(group_by) =>
                onChange({ ...value, group_by: group_by.map(String) })
              }
            />
          </Labeled>
        </div>
      </Section>
      <Section
        title={i18nT("Approved sources")}
        description={i18nT(
          "Only these tables, entities and relationships feed the calculation.",
        )}
        flush
      >
        {value.sources.length > 0 && (
          <table className={dataTable.root}>
            <thead className={dataTable.head}>
              <tr>
                <th className={dataTable.th}>{i18nT("Source")}</th>
                <th className={`${dataTable.th} w-10`}>
                  <span className="sr-only">{i18nT("Actions")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {value.sources.map((source, index) => {
                const name =
                  sourceNames[`${source.kind}:${source.id}`] ||
                  options.asset_kinds.find((item) => item.id === source.kind)
                    ?.name ||
                  i18nT("Selected source");
                return (
                  <tr
                    key={`${source.kind}:${source.id}`}
                    className={dataTable.row}
                  >
                    <td className={`${dataTable.td} break-words`}>{name}</td>
                    <td className={`${dataTable.td} text-right`}>
                      <RowRemoveAction
                        label={i18nT("Remove {name}", { name })}
                        onClick={() =>
                          onChange({
                            ...value,
                            sources: value.sources.filter(
                              (_, i) => i !== index,
                            ),
                          })
                        }
                      />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        <div
          className={
            value.sources.length > 0 ? "border-t bg-muted/30 p-3" : "p-3"
          }
        >
          <SourcePicker
            context={context}
            options={options}
            kinds={["datatable", "entity", "relationship"]}
            onPick={(source) => {
              rememberSource(source.kind, source.id, source.name);
              if (
                !value.sources.some(
                  (item) => item.kind === source.kind && item.id === source.id,
                )
              )
                onChange({
                  ...value,
                  sources: [
                    ...value.sources,
                    { kind: source.kind, id: source.id, properties: [] },
                  ],
                });
            }}
          />
        </div>
      </Section>
      <Section
        title={i18nT("Who it covers")}
        description={i18nT(
          "The population the number is calculated over. Leave both parts empty to cover everyone in the sources.",
        )}
      >
        <div className="flex flex-col gap-5">
          <Labeled
            label={i18nT("Fixed group of individuals ({count})", {
              count: value.cohort.unit_ids.length,
            })}
            help={i18nT(
              "Optional. List identifiers to cover only these individuals.",
            )}
          >
            <ScalarValues
              suggestions={fields.properties.map((item) => item.id)}
              label={i18nT("Individual identifier")}
              values={value.cohort.unit_ids}
              onChange={(unit_ids) =>
                onChange({ ...value, cohort: { ...value.cohort, unit_ids } })
              }
            />
          </Labeled>
          <div className="flex flex-col gap-2">
            <span className="text-xs font-medium">
              {i18nT("Cohort conditions")}
            </span>
            {value.cohort.conditions.map((condition, index) => (
              <div
                key={index}
                className="group/row flex items-start gap-2 rounded-lg border bg-surface-sunken p-2"
              >
                <div className="min-w-0 flex-1">
                  <PredicateEditor
                    plain
                    value={condition}
                    onChange={(next) =>
                      setConditions(
                        value.cohort.conditions.map((item, i) =>
                          i === index ? next : item,
                        ),
                      )
                    }
                  />
                </div>
                <RowRemoveAction
                  label={i18nT("Remove condition")}
                  onClick={() =>
                    setConditions(
                      value.cohort.conditions.filter((_, i) => i !== index),
                    )
                  }
                />
              </div>
            ))}
            <AddButton
              onClick={() =>
                setConditions([
                  ...value.cohort.conditions,
                  { path: [""], operator: "equals", values: [] },
                ])
              }
            >
              {i18nT("Add cohort condition")}
            </AddButton>
          </div>
        </div>
      </Section>
      <BenchmarkAudience
        value={value.resultaudience}
        onChange={(resultaudience) => onChange({ ...value, resultaudience })}
        dimensions={dimensions}
        keys={keys}
      />
      <Section
        title={i18nT("Privacy")}
        description={i18nT(
          "These controls keep one person's data from being worked out from the result.",
        )}
      >
        <div className="grid gap-4 sm:grid-cols-2">
          {numberField(
            i18nT("Minimum distinct individuals"),
            i18nT(
              "A result is hidden unless at least this many different individuals contribute to it.",
            ),
            "min_distinct_units",
            2,
          )}
          {numberField(
            i18nT("Contributions per individual"),
            i18nT(
              "The most records from one individual that count toward a result.",
            ),
            "max_contributions_per_unit",
            1,
          )}
          {numberField(
            i18nT("Maximum individual share"),
            i18nT(
              "A result is hidden if one individual makes up more than this share of it. Enter 0.2 for 20 percent.",
            ),
            "max_dominance",
            0.001,
            "any",
            1,
          )}
          {numberField(
            i18nT("Minimum changed individuals"),
            i18nT(
              "A refreshed result is shown only when at least this many individuals changed since the last release.",
            ),
            "min_changed_units",
            2,
          )}
          {value.metric.operation !== "count" && (
            <>
              <Field
                label={i18nT("Lower value bound")}
                help={i18nT(
                  "The lowest value one individual can add. Smaller values are treated as this number.",
                )}
              >
                <input
                  className={fieldClass}
                  name="lower"
                  type="number"
                  step="any"
                  required
                  defaultValue={privacy.value_bounds?.[0] ?? 0}
                />
              </Field>
              <Field
                label={i18nT("Upper value bound")}
                help={i18nT(
                  "The highest value one individual can add. Larger values are treated as this number.",
                )}
              >
                <input
                  className={fieldClass}
                  name="upper"
                  type="number"
                  step="any"
                  required
                  defaultValue={privacy.value_bounds?.[1] ?? 1000}
                />
              </Field>
            </>
          )}
        </div>
        <p className="mt-4 text-xs leading-5 text-muted-foreground">
          {i18nT(
            "Results share one project disclosure history. Small groups, overlapping groups, revealing comparisons, and dominant contributors are suppressed.",
          )}
        </p>
      </Section>
    </>
  );
}
