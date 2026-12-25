import { IconAction } from "@/components/ui/icon-action";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { IconTrash } from "@tabler/icons-react";
import { type AccessKey, type Dimension } from "./api";
import type { BenchmarkDefinition } from "./benchmarkTypes";
import { ChipGroup } from "@/components/ui/chip";
import { Field, fieldClass } from "@/components/ui/field";
import { AddButton, Section } from "@/components/ui/section";

type Audience = BenchmarkDefinition["resultaudience"];

function Chips({
  items,
  selected,
  onToggle,
}: {
  items: AccessKey[];
  selected: string[];
  onToggle: (id: string, on: boolean) => void;
}) {
  return (
    <ChipGroup
      label={i18nT("Keys")}
      items={items}
      selected={selected}
      onToggle={onToggle}
      className="max-h-40 overflow-y-auto"
    />
  );
}

export function BenchmarkAudience({
  value,
  onChange,
  dimensions,
  keys,
}: {
  value: Audience;
  onChange: (audience: Audience) => void;
  dimensions: Dimension[];
  keys: AccessKey[];
}) {
  const markingKeys = keys.filter((key) =>
    dimensions.some(
      (dimension) =>
        dimension.id === key.dimension_id && dimension.kind === "marking",
    ),
  );
  return (
    <Section
      title={i18nT("Who can see it")}
      description={i18nT(
        "Choose who may read the released numbers. They never see the records behind them.",
      )}
    >
      <div className="flex flex-col gap-4">
        {value.scopes.map((scope, index) => (
          <div
            key={index}
            className="flex flex-col gap-3 rounded-lg border bg-surface-sunken p-3"
          >
            <div className="flex items-end gap-2">
              <Field label={i18nT("Viewers must belong to")} className="flex-1">
                <select
                  className={fieldClass}
                  aria-label={i18nT("Result audience dimension")}
                  required
                  value={scope.dimension_id}
                  onChange={(event) =>
                    onChange({
                      ...value,
                      scopes: value.scopes.map((item, i) =>
                        i === index
                          ? {
                              dimension_id: event.target.value,
                              acceptable_keys: [],
                            }
                          : item,
                      ),
                    })
                  }
                >
                  <option value="">{i18nT("Choose dimension")}</option>
                  {dimensions
                    .filter((item) => item.kind === "scope")
                    .map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.name}
                      </option>
                    ))}
                </select>
              </Field>
              <IconAction
                label={i18nT("Remove audience requirement")}
                size="compact"
                tone="danger"
                className="mb-0.5"
                onClick={() =>
                  onChange({
                    ...value,
                    scopes: value.scopes.filter((_, i) => i !== index),
                  })
                }
              >
                <IconTrash size={14} />
              </IconAction>
            </div>
            {scope.dimension_id && (
              <Chips
                items={keys.filter(
                  (item) => item.dimension_id === scope.dimension_id,
                )}
                selected={scope.acceptable_keys}
                onToggle={(id, on) =>
                  onChange({
                    ...value,
                    scopes: value.scopes.map((audience, i) =>
                      i === index
                        ? {
                            ...audience,
                            acceptable_keys: on
                              ? [...audience.acceptable_keys, id]
                              : audience.acceptable_keys.filter(
                                  (key) => key !== id,
                                ),
                          }
                        : audience,
                    ),
                  })
                }
              />
            )}
            {scope.acceptable_keys.length === 0 && (
              <p className="text-caption text-muted-foreground">
                {i18nT(
                  "Pick at least one value. With none picked, nobody meets this requirement.",
                )}
              </p>
            )}
          </div>
        ))}
        <AddButton
          onClick={() =>
            onChange({
              ...value,
              scopes: [
                ...value.scopes,
                { dimension_id: "", acceptable_keys: [] },
              ],
            })
          }
        >
          {i18nT("Add audience requirement")}
        </AddButton>
        {markingKeys.length > 0 && (
          <div className="flex flex-col gap-1.5">
            <span className="text-xs font-medium">
              {i18nT("Required clearances")}
            </span>
            <Chips
              items={markingKeys}
              selected={value.markings}
              onToggle={(id, on) =>
                onChange({
                  ...value,
                  markings: on
                    ? [...value.markings, id]
                    : value.markings.filter((key) => key !== id),
                })
              }
            />
            <span className="text-caption leading-4 text-muted-foreground">
              {i18nT(
                "Viewers must hold every clearance picked here. Leave all unpicked to require none.",
              )}
            </span>
          </div>
        )}
        {value.scopes.length === 0 && value.markings.length === 0 && (
          <p className="text-xs text-muted-foreground">
            {i18nT(
              "No audience restrictions. Approval releases these results to all project viewers.",
            )}
          </p>
        )}
      </div>
    </Section>
  );
}
