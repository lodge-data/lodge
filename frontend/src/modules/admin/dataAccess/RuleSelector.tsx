import { defineSourceText as i18nT } from "@/lib/i18n";
import { useEffect, useState } from "react";
import { RuleConditions } from "./RuleConditions";
import { ScalarValues } from "./ScalarValues";
import { PredicateEditor } from "./PredicateEditor";
import { SourcePicker } from "./SourcePicker";
import {
  accessRequest,
  type AccessContext,
  type Definition,
  type Options,
} from "./api";
import { ChipGroup } from "@/components/ui/chip";
import { Field, fieldClass } from "@/components/ui/field";
import { Section } from "@/components/ui/section";

export function RuleSelector({
  rule,
  onChange,
  options,
  context,
  targetEditable,
}: {
  rule: Definition;
  onChange: (value: Definition) => void;
  options: Options;
  context: AccessContext;
  targetEditable: boolean;
}) {
  const grant = rule.kind === "grant";
  const tableRows = !grant && rule.target === "table_rows";
  const [tableName, setTableName] = useState("");
  useEffect(() => {
    let live = true;
    setTableName("");
    if (!rule.table_id) return;
    void accessRequest<{ sources: { id: string; name: string }[] }>(
      context,
      `/sources?kind=datatable&selected=${encodeURIComponent(rule.table_id)}`,
    )
      .then((data) => {
        if (live)
          setTableName(data.sources[0]?.name ?? i18nT("Unavailable table"));
      })
      .catch(() => {
        if (live) setTableName(i18nT("Unavailable table"));
      });
    return () => {
      live = false;
    };
  }, [context, rule.table_id]);
  const updateSelector = (fields: Partial<Definition["selector"]>) =>
    onChange({ ...rule, selector: { ...rule.selector, ...fields } });
  const selectSource = (source: Definition["selector"]["source"]) =>
    onChange({
      ...rule,
      selector: {
        source,
        ...(source === "direct"
          ? { principal_kind: "user", principal_id: "" }
          : source === "role" || source === "group"
            ? { selector_id: "" }
            : source === "claim"
              ? {
                  claim_condition: {
                    path: [""],
                    operator: "exists",
                    values: [],
                  },
                }
              : {}),
      },
    });
  return (
    <>
      <Section
        title={grant ? i18nT("Which people") : i18nT("Which records")}
        description={
          grant
            ? i18nT("Choose who receives the keys below.")
            : i18nT("Choose what kind of data this rule labels.")
        }
      >
        {grant ? (
          <div className="grid gap-4 sm:grid-cols-2">
            <Field
              label={i18nT("People are chosen by")}
              help={i18nT(
                "Roles and groups keep the rule current as people join or leave.",
              )}
            >
              <select
                className={fieldClass}
                aria-label={i18nT("Grant recipients")}
                value={rule.selector.source ?? "direct"}
                onChange={(e) =>
                  selectSource(
                    e.target.value as Definition["selector"]["source"],
                  )
                }
              >
                <option value="direct">{i18nT("One person")}</option>
                <option value="role">{i18nT("Role")}</option>
                <option value="group">{i18nT("Group")}</option>
                <option value="claim">{i18nT("Verified sign-in claim")}</option>
                <option value="linked_entity">{i18nT("Linked records")}</option>
                <option value="capability">
                  {i18nT("Project permission")}
                </option>
              </select>
            </Field>
            {rule.selector.source === "direct" && (
              <>
                <Field label={i18nT("Type of recipient")}>
                  <select
                    className={fieldClass}
                    aria-label={i18nT("Recipient type")}
                    value={rule.selector.principal_kind ?? "user"}
                    onChange={(e) =>
                      updateSelector({
                        principal_kind: e.target.value,
                        principal_id: "",
                      })
                    }
                  >
                    <option value="user">{i18nT("Person")}</option>
                    <option value="guest">{i18nT("Guest")}</option>
                    <option value="service_account">
                      {i18nT("Service account")}
                    </option>
                  </select>
                </Field>
                <Field label={i18nT("Recipient")}>
                  <select
                    className={fieldClass}
                    aria-label={i18nT("Recipient")}
                    value={rule.selector.principal_id ?? ""}
                    onChange={(event) =>
                      updateSelector({ principal_id: event.target.value })
                    }
                    required
                  >
                    <option value="">{i18nT("Choose recipient")}</option>
                    {options[
                      rule.selector.principal_kind === "guest"
                        ? "guests"
                        : rule.selector.principal_kind === "service_account"
                          ? "service_accounts"
                          : "users"
                    ].map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.name}
                      </option>
                    ))}
                  </select>
                </Field>
              </>
            )}
            {(rule.selector.source === "role" ||
              rule.selector.source === "group") && (
              <Field
                label={
                  rule.selector.source === "role"
                    ? i18nT("Role")
                    : i18nT("Group")
                }
              >
                <select
                  className={fieldClass}
                  aria-label={
                    rule.selector.source === "role"
                      ? i18nT("Role")
                      : i18nT("Group")
                  }
                  value={rule.selector.selector_id ?? ""}
                  onChange={(e) =>
                    updateSelector({ selector_id: e.target.value })
                  }
                >
                  <option value="">
                    {rule.selector.source === "role"
                      ? i18nT("Choose role")
                      : i18nT("Choose group")}
                  </option>
                  {options[
                    rule.selector.source === "role" ? "roles" : "groups"
                  ].map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </Field>
            )}
            {rule.selector.source === "role" && (
              <Field label={i18nT("Count people who hold the role")}>
                <select
                  className={fieldClass}
                  aria-label={i18nT("Role membership")}
                  value={rule.selector.role_scope ?? "effective"}
                  onChange={(event) =>
                    updateSelector({
                      role_scope: event.target.value as "effective" | "project",
                    })
                  }
                >
                  <option value="effective">
                    {i18nT("Any assigned role")}
                  </option>
                  <option value="project">{i18nT("Project membership")}</option>
                </select>
              </Field>
            )}
            <Field
              label={
                rule.selector.source === "capability"
                  ? i18nT("Project permission")
                  : i18nT("Also require a project permission")
              }
            >
              <select
                className={fieldClass}
                aria-label={i18nT("Required project permission")}
                value={rule.selector.required_capability ?? ""}
                required={rule.selector.source === "capability"}
                onChange={(event) =>
                  updateSelector({
                    required_capability: event.target.value || null,
                  })
                }
              >
                <option value="">
                  {rule.selector.source === "capability"
                    ? i18nT("Choose project permission")
                    : i18nT("No permission condition")}
                </option>
                {options.capabilities.map((item) => (
                  <option key={item.id} value={item.id}>
                    {i18nT("{key}: {description}", {
                      key: item.key ?? item.id,
                      description: item.name,
                    })}
                  </option>
                ))}
              </select>
            </Field>
            {rule.selector.source === "claim" && (
              <div className="grid gap-1.5 sm:col-span-2">
                <span className="text-xs font-medium">
                  {i18nT("Sign-in claim must match")}
                </span>
                <PredicateEditor
                  claim
                  value={
                    rule.selector.claim_condition ?? {
                      path: [""],
                      operator: "exists",
                      values: [],
                    }
                  }
                  onChange={(claim_condition) =>
                    updateSelector({ claim_condition })
                  }
                />
              </div>
            )}
          </div>
        ) : (
          <div className="grid gap-4">
            <Field
              label={i18nT("This rule labels")}
              help={
                targetEditable
                  ? undefined
                  : i18nT(
                      "The kind of data cannot change after the rule is saved.",
                    )
              }
              className="sm:max-w-xs"
            >
              <select
                className={fieldClass}
                aria-label={i18nT("Classification applies to")}
                disabled={!targetEditable}
                value={rule.target ?? "record"}
                onChange={(event) =>
                  onChange({
                    ...rule,
                    target: event.target.value as "record" | "table_rows",
                    table_id: null,
                    properties: [],
                    scopes: [],
                    selector: {
                      asset_kinds: [
                        event.target.value === "table_rows"
                          ? "datatable"
                          : "entity",
                      ],
                      entity_types: [],
                      conditions: [],
                    },
                  })
                }
              >
                <option value="record">{i18nT("Records and assets")}</option>
                <option value="table_rows">
                  {i18nT("Rows within a table")}
                </option>
              </select>
            </Field>
            {tableRows ? (
              <div className="grid gap-2">
                <span className="text-xs font-medium">{i18nT("Table")}</span>
                {rule.table_id && (
                  <span className="text-meta">
                    {tableName || i18nT("Loading table")}
                  </span>
                )}
                {targetEditable && (
                  <SourcePicker
                    context={context}
                    options={options}
                    kinds={["datatable"]}
                    onPick={(source) =>
                      onChange({ ...rule, table_id: source.id })
                    }
                  />
                )}
              </div>
            ) : (
              <div className="grid gap-1.5">
                <span className="text-xs font-medium">
                  {i18nT("Kinds of data")}
                </span>
                <ChipGroup
                  label={i18nT("Kinds of data")}
                  items={options.asset_kinds}
                  selected={rule.selector.asset_kinds ?? []}
                  onToggle={(id, on) =>
                    updateSelector({
                      asset_kinds: on
                        ? [...(rule.selector.asset_kinds ?? []), id]
                        : rule.selector.asset_kinds?.filter(
                            (item) => item !== id,
                          ),
                    })
                  }
                />
              </div>
            )}
            {rule.selector.asset_kinds?.some(
              (kind) => kind === "entity" || kind === "relationship",
            ) && (
              <div className="grid gap-1.5">
                <span className="text-xs font-medium">
                  {i18nT("Record types")}
                </span>
                <ScalarValues
                  suggestions={options.field_options?.record_types.map(
                    (item) => item.id,
                  )}
                  label={i18nT("Record type")}
                  textOnly
                  values={rule.selector.entity_types ?? []}
                  onChange={(values) =>
                    updateSelector({ entity_types: values.map(String) })
                  }
                />
                <span className="text-caption text-muted-foreground">
                  {i18nT("Leave empty to match every type.")}
                </span>
              </div>
            )}
          </div>
        )}
      </Section>
      {!grant && (
        <RuleConditions rule={rule} onChange={onChange} tableRows={tableRows} />
      )}
    </>
  );
}
