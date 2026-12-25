import { IconAction } from "@/components/ui/icon-action";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { IconX } from "@tabler/icons-react";
import { ScalarValues } from "./ScalarValues";
import { RuleSelector } from "./RuleSelector";
import { ValuesEditor } from "./ValuesEditor";
import { newValue as choice } from "./valueFactories";
import {
  type AccessContext,
  type AccessKey,
  type Definition,
  type Dimension,
  type Options,
  type Scope,
} from "./api";
import { operationName, operations as allOperations } from "./markings/api";
import { ChipGroup } from "@/components/ui/chip";
import { Field, fieldClass } from "@/components/ui/field";
import { AddButton, Section } from "@/components/ui/section";

const ALL_OPERATIONS = [
  "read",
  "write",
  "export",
  "embed",
  "agent",
  "aggregate",
] as const;

export function RuleFields({
  definition: rule,
  onChange,
  dimensions,
  markingKeys,
  options,
  context,
  targetEditable,
}: {
  definition: Definition;
  onChange: (value: Definition) => void;
  dimensions: Dimension[];
  markingKeys: AccessKey[];
  options: Options;
  context: AccessContext;
  targetEditable: boolean;
}) {
  const grant = rule.kind === "grant";
  const tableRows = !grant && rule.target === "table_rows";
  const updateScope = (index: number, next: Scope) =>
    onChange({
      ...rule,
      scopes: rule.scopes.map((scope, i) => (i === index ? next : scope)),
    });
  const scopeDimensions = dimensions.filter(
    (dimension) => dimension.kind === "scope",
  );
  const held = grant ? (rule.clearances ?? []) : (rule.markings ?? []);
  const operations: string[] = rule.operations ?? [...ALL_OPERATIONS];
  return (
    <div className="grid gap-5">
      <RuleSelector
        rule={rule}
        onChange={onChange}
        options={options}
        context={context}
        targetEditable={targetEditable}
      />
      <Section
        title={grant ? i18nT("Keys to give") : i18nT("Keys to apply")}
        description={
          grant
            ? i18nT("Everyone chosen above receives these keys.")
            : i18nT(
                "Matching records carry these keys. Only people who hold them can do the protected actions.",
              )
        }
      >
        <div className="grid gap-4">
          {rule.scopes.length === 0 && (
            <p className="text-xs text-muted-foreground">
              {i18nT("No dimension keys yet.")}
            </p>
          )}
          {rule.scopes.map((scope, index) => (
            <div
              key={index}
              className="grid gap-3 rounded-lg border bg-surface-sunken p-3"
            >
              <div className="flex flex-wrap items-end gap-3">
                <Field
                  label={i18nT("Dimension")}
                  className="min-w-48 flex-1 sm:max-w-xs"
                >
                  <select
                    className={fieldClass}
                    aria-label={i18nT("Dimension {number}", {
                      number: index + 1,
                    })}
                    value={scope.dimension_id}
                    onChange={(e) =>
                      updateScope(index, {
                        ...scope,
                        dimension_id: e.target.value,
                      })
                    }
                  >
                    <option value="">{i18nT("Choose dimension")}</option>
                    {scopeDimensions.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.name}
                      </option>
                    ))}
                  </select>
                </Field>
                {!grant && (
                  <Field label={i18nT("Matching keys")}>
                    <select
                      className={fieldClass}
                      aria-label={i18nT("Required key match")}
                      value={scope.match ?? "any"}
                      onChange={(event) =>
                        updateScope(index, {
                          ...scope,
                          match: event.target.value as "any" | "all",
                        })
                      }
                    >
                      <option value="any">{i18nT("At least one value")}</option>
                      <option value="all">{i18nT("Every value")}</option>
                    </select>
                  </Field>
                )}
                <IconAction
                  label={i18nT("Remove dimension {number}", {
                    number: index + 1,
                  })}
                  size="compact"
                  className="mb-0.5 ml-auto"
                  onClick={() =>
                    onChange({
                      ...rule,
                      scopes: rule.scopes.filter((_, i) => i !== index),
                    })
                  }
                >
                  <IconX size={14} />
                </IconAction>
              </div>
              {grant && (
                <label className="flex w-fit items-center gap-2 text-meta">
                  <input
                    type="checkbox"
                    checked={scope.whole_dimension ?? false}
                    onChange={(e) =>
                      updateScope(index, {
                        dimension_id: scope.dimension_id,
                        whole_dimension: e.target.checked,
                        ...(e.target.checked
                          ? {}
                          : { values: choice("constant") }),
                      })
                    }
                  />
                  {i18nT("All keys in this dimension")}
                </label>
              )}
              {!scope.whole_dimension && (
                <ValuesEditor
                  tableRows={tableRows}
                  grant={grant}
                  options={options}
                  value={scope.values ?? choice("constant")}
                  onChange={(values) =>
                    updateScope(index, { ...scope, values })
                  }
                />
              )}
            </div>
          ))}
          <AddButton
            onClick={() =>
              onChange({
                ...rule,
                scopes: [
                  ...rule.scopes,
                  {
                    dimension_id: scopeDimensions[0]?.id ?? "",
                    values: choice("constant"),
                    ...(grant ? { whole_dimension: false } : {}),
                  },
                ],
              })
            }
          >
            {i18nT("Add dimension")}
          </AddButton>
          <div className="grid gap-1.5 border-t pt-4">
            <span className="text-xs font-medium">
              {grant
                ? i18nT("Clearances to give")
                : i18nT("Clearances required")}
            </span>
            {markingKeys.length === 0 ? (
              <span className="text-xs text-muted-foreground">
                {i18nT("No clearance keys configured.")}
              </span>
            ) : (
              <div className="max-h-40 overflow-y-auto">
                <ChipGroup
                  label={
                    grant
                      ? i18nT("Clearances to give")
                      : i18nT("Clearances required")
                  }
                  items={markingKeys.map((item) => ({
                    id: item.id,
                    name: `${dimensions.find((d) => d.id === item.dimension_id)?.name ?? ""}: ${item.name}`,
                  }))}
                  selected={held}
                  onToggle={(id, on) =>
                    onChange({
                      ...rule,
                      [grant ? "clearances" : "markings"]: on
                        ? [...held, id]
                        : held.filter((item) => item !== id),
                    })
                  }
                />
              </div>
            )}
          </div>
        </div>
      </Section>
      {!grant && (
        <Section
          title={i18nT("Protected actions")}
          description={i18nT(
            "People without the keys are blocked from the actions you select.",
          )}
        >
          <ChipGroup
            label={i18nT("Actions restricted")}
            items={allOperations.map((id) => ({
              id,
              name: operationName(id),
            }))}
            selected={operations}
            onToggle={(id, on) =>
              onChange({
                ...rule,
                operations: on
                  ? [...operations, id]
                  : operations.filter((item) => item !== id),
              } as Definition)
            }
          />
        </Section>
      )}
      {!grant && !tableRows && (
        <Section
          title={i18nT("Protected fields")}
          description={i18nT(
            "No selected fields applies the rule to whole records.",
          )}
        >
          <ScalarValues
            suggestions={options.field_options?.properties.map(
              (item) => item.id,
            )}
            label={i18nT("Protected property or column")}
            textOnly
            values={rule.properties ?? []}
            onChange={(values) =>
              onChange({ ...rule, properties: values.map(String) })
            }
          />
        </Section>
      )}
    </div>
  );
}
