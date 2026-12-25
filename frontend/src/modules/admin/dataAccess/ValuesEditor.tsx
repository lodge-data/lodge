import { SuggestedInput } from "./SuggestedInput";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { Button } from "@/components/ui/button";
import { type Options, type Step, type Values } from "./api";
import { cn } from "@/lib/utils";
import { ScalarValues } from "./ScalarValues";
import { newValue, emptyStep } from "./valueFactories";
import { PathEditor } from "./PathEditor";
import { fieldClass } from "@/components/ui/field";
import { AddButton } from "@/components/ui/section";

export function ValuesEditor({
  value,
  onChange,
  grant,
  options,
  alternatives = true,
  tableRows = false,
}: {
  value: Values;
  onChange: (value: Values) => void;
  grant: boolean;
  options: Options;
  alternatives?: boolean;
  tableRows?: boolean;
}) {
  const path = value.path ?? [];
  type Option = NonNullable<Values["any_of"]>[number];
  const updateOption = (index: number, update: (option: Option) => Option) =>
    onChange({
      ...value,
      any_of: value.any_of?.map((item, i) => (i === index ? update(item) : item)),
    });
  return (
    <div className="grid min-w-0 gap-2.5">
      <select
        className={cn(fieldClass, "w-auto")}
        aria-label={i18nT("Key values from")}
        value={value.source}
        onChange={(e) =>
          onChange(
            tableRows && e.target.value === "field"
              ? { source: "field", path: [""] }
              : newValue(e.target.value as Values["source"]),
          )
        }
      >
        <option value="constant">{i18nT("Fixed values")}</option>
        {!grant && (
          <>
            <option value="field">
              {tableRows ? i18nT("Table column") : i18nT("Record property")}
            </option>
            {!tableRows && (
              <>
                <option value="record_id">{i18nT("Record identity")}</option>
                <option value="identifier">
                  {i18nT("Validated identity")}
                </option>
              </>
            )}
            {alternatives && (
              <option value="alternatives">
                {i18nT("Alternative complete key sets")}
              </option>
            )}
          </>
        )}
        {grant && <option value="claim">{i18nT("Sign-in claim")}</option>}
        {!tableRows && (
          <option value="related">{i18nT("Related records")}</option>
        )}
      </select>
      {value.source === "constant" && (
        <ScalarValues
          values={value.values ?? []}
          onChange={(values) => onChange({ ...value, values })}
        />
      )}
      {(value.source === "field" || value.source === "claim") && (
        <PathEditor
          label={
            value.source === "claim"
              ? i18nT("Claim path")
              : tableRows
                ? i18nT("Table column")
                : i18nT("Record property")
          }
          record={value.source === "field" && !tableRows}
          value={path as string[]}
          onChange={(path) => onChange({ ...value, path })}
        />
      )}
      {value.source === "identifier" && (
        <>
          <select
            className={cn(fieldClass, "w-auto")}
            aria-label={i18nT("Identity namespace")}
            required
            value={value.namespace_id ?? ""}
            onChange={(event) =>
              onChange({ ...value, namespace_id: event.target.value })
            }
          >
            <option value="">{i18nT("Choose identity")}</option>
            {options.identity_namespaces.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
          <input
            className={cn(fieldClass, "w-48")}
            aria-label={i18nT("Identity key prefix")}
            placeholder={i18nT("Key prefix")}
            value={value.key_prefix ?? ""}
            onChange={(event) =>
              onChange({ ...value, key_prefix: event.target.value })
            }
          />
        </>
      )}
      {value.source === "field" && (
        <details>
          <summary className="cursor-pointer text-xs text-muted-foreground hover:text-foreground">
            {i18nT("Identity normalization")}
          </summary>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            <select
              className={cn(fieldClass, "w-auto")}
              aria-label={i18nT("Normalize property as identity")}
              value={value.identity_namespace ?? ""}
              onChange={(event) =>
                onChange({
                  ...value,
                  identity_namespace: event.target.value || null,
                })
              }
            >
              <option value="">{i18nT("Original value")}</option>
              {options.identity_namespaces.map((item) => (
                <option key={item.id} value={item.key}>
                  {item.name}
                </option>
              ))}
            </select>
            <input
              className={cn(fieldClass, "w-48")}
              aria-label={i18nT("Property key prefix")}
              placeholder={i18nT("Key prefix")}
              value={value.key_prefix ?? ""}
              onChange={(event) =>
                onChange({ ...value, key_prefix: event.target.value })
              }
            />
          </div>
        </details>
      )}
      {value.source === "alternatives" && (
        <div className="grid gap-2">
          {(value.any_of ?? []).map((option, optionIndex) => (
            <div
              key={optionIndex}
              className="grid gap-2.5 rounded-lg border bg-surface-sunken p-3"
            >
              <div className="flex flex-wrap items-center gap-2">
                <strong className="text-xs font-medium">
                  {i18nT("Complete alternative {number}", {
                    number: optionIndex + 1,
                  })}
                </strong>
                <select
                  className={cn(fieldClass, "w-auto")}
                  aria-label={i18nT("Keys this alternative requires")}
                  value={option.match ?? "all"}
                  onChange={(event) =>
                    updateOption(optionIndex, (item) => ({
                      ...item,
                      match: event.target.value as "all" | "any",
                    }))
                  }
                >
                  <option value="all">{i18nT("Every key it names")}</option>
                  <option value="any">{i18nT("Any one key it names")}</option>
                </select>
              </div>
              {option.all_of.map((term, termIndex) => (
                <div key={termIndex} className="grid gap-1">
                  <ValuesEditor
                    value={term}
                    grant={false}
                    options={options}
                    alternatives={false}
                    tableRows={tableRows}
                    onChange={(next) =>
                      updateOption(optionIndex, (item) => ({
                        ...item,
                        all_of: item.all_of.map((expression, j) =>
                          j === termIndex ? next : expression,
                        ),
                      }))
                    }
                  />
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={() =>
                      updateOption(optionIndex, (item) => ({
                        ...item,
                        all_of: item.all_of.filter((_, j) => j !== termIndex),
                      }))
                    }
                  >
                    {i18nT("Remove requirement")}
                  </Button>
                </div>
              ))}
              <div className="flex flex-wrap gap-1">
                <AddButton
                  onClick={() =>
                    updateOption(optionIndex, (item) => ({
                      ...item,
                      all_of: [...item.all_of, newValue("constant")],
                    }))
                  }
                >
                  {i18nT("Add required key set")}
                </AddButton>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() =>
                    onChange({
                      ...value,
                      any_of: value.any_of?.filter((_, i) => i !== optionIndex),
                    })
                  }
                >
                  {i18nT("Remove alternative")}
                </Button>
              </div>
            </div>
          ))}
          <AddButton
            onClick={() =>
              onChange({
                ...value,
                any_of: [
                  ...(value.any_of ?? []),
                  { all_of: [newValue("constant")] },
                ],
              })
            }
          >
            {i18nT("Add alternative")}
          </AddButton>
        </div>
      )}
      {value.source === "related" && (
        <div className="grid gap-2.5 rounded-lg border bg-surface-sunken p-3">
          {(path as Step[]).map((step, index) => (
            <div key={index} className="flex flex-wrap items-center gap-1.5">
              <select
                className={cn(fieldClass, "w-auto")}
                aria-label={i18nT("Relationship {number} kind", {
                  number: index + 1,
                })}
                value={step.domain}
                onChange={(e) =>
                  onChange({
                    ...value,
                    path: (path as Step[]).map((item, i) =>
                      i === index
                        ? { ...item, domain: e.target.value as Step["domain"] }
                        : item,
                    ),
                  })
                }
              >
                <option value="entity">{i18nT("Relationship")}</option>
                <option value="lineage">{i18nT("Source or output")}</option>
              </select>
              <SuggestedInput
                choices={
                  step.domain === "entity"
                    ? (options.field_options?.relationships ?? [])
                    : []
                }
                className={cn(fieldClass, "min-w-40 flex-1")}
                aria-label={i18nT("Relationship {number} name", {
                  number: index + 1,
                })}
                placeholder={i18nT("Relationship name")}
                value={step.relationship_type}
                onValueChange={(next) =>
                  onChange({
                    ...value,
                    path: (path as Step[]).map((item, i) =>
                      i === index ? { ...item, relationship_type: next } : item,
                    ),
                  })
                }
              />
              <select
                className={cn(fieldClass, "w-auto")}
                aria-label={i18nT("Relationship {number} direction", {
                  number: index + 1,
                })}
                value={step.direction}
                onChange={(e) =>
                  onChange({
                    ...value,
                    path: (path as Step[]).map((item, i) =>
                      i === index
                        ? {
                            ...item,
                            direction: e.target.value as Step["direction"],
                          }
                        : item,
                    ),
                  })
                }
              >
                <option value="outgoing">{i18nT("To related record")}</option>
                <option value="incoming">{i18nT("From related record")}</option>
              </select>
              {path.length > 1 && (
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() =>
                    onChange({
                      ...value,
                      path: (path as Step[]).filter((_, i) => i !== index),
                    })
                  }
                >
                  {i18nT("Remove")}
                </Button>
              )}
            </div>
          ))}
          {path.length < 4 && (
            <AddButton
              onClick={() =>
                onChange({ ...value, path: [...(path as Step[]), emptyStep()] })
              }
            >
              {i18nT("Follow another relationship")}
            </AddButton>
          )}
          <select
            className={cn(fieldClass, "w-auto")}
            aria-label={i18nT("Value from related record")}
            value={value.value?.source ?? "record_id"}
            onChange={(e) =>
              onChange({
                ...value,
                value: newValue(e.target.value as Values["source"]),
              })
            }
          >
            <option value="record_id">
              {i18nT("Related record identity")}
            </option>
            <option value="field">{i18nT("Related record property")}</option>
          </select>
          {value.value?.source === "field" && (
            <PathEditor
              record
              label={i18nT("Related record property")}
              value={(value.value.path as string[]) ?? []}
              onChange={(path) =>
                onChange({
                  ...value,
                  value: { ...value.value, source: "field", path },
                })
              }
            />
          )}
        </div>
      )}
    </div>
  );
}
