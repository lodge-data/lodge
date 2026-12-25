import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

type Rule = Record<string, unknown>;
export function ResolutionConstraints({
  rules,
  propertyNames = [],
  onChange,
}: {
  rules: Rule[];
  propertyNames?: string[];
  onChange?: (rules: Rule[]) => void;
}) {
  const [aliasError, setAliasError] = useState<string | null>(null);
  const update = (index: number, patch: Rule) =>
    onChange?.(rules.map((r, i) => {
      if (i !== index) return r;
      const next = { ...r, ...patch };
      if (next.value_aliases && !Object.keys(next.value_aliases as object).length) delete next.value_aliases;
      return next;
    }));
  return (
    <section
      aria-label="Never merge rules"
      className="border-t border-border px-3 py-2 text-xs"
    >
      <div className="flex items-center justify-between">
        <h3 className="font-medium">Never merge rules</h3>
        {onChange && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() =>
              onChange([
                ...rules,
                {
                  kind: "conflicting_property",
                  path: propertyNames[0] ?? "",
                  required: true,
                  normalization: "text",
                  blocking: false,
                },
              ])
            }
          >
            Add rule
          </Button>
        )}
      </div>
      {!rules.length && (
        <p className="py-2 text-muted-foreground">
          No additional rules configured.
        </p>
      )}
      {aliasError && (
        <p role="alert" className="text-destructive">
          {aliasError}
        </p>
      )}
      <div className="max-h-64 overflow-auto divide-y divide-border">
        {rules.map((rule, index) => {
          const path = Array.isArray(rule.path)
            ? rule.path.join(".")
            : String(rule.path ?? "");
          const aliases = Object.entries(
            (rule.value_aliases ?? {}) as Record<string, string>,
          );
          if (rule.kind !== "conflicting_property")
            return (
              <p key={index} className="py-2">
                {String(rule.kind ?? "Saved constraint").replaceAll("_", " ")} ·
                preserved
              </p>
            );
          return (
            <div key={index} className="space-y-2 py-2">
              {onChange ? (
                <label className="flex items-center gap-2">
                  Field
                  <Input
                    aria-label={`Rule ${index + 1} field`}
                    value={path}
                    onChange={(event) =>
                      update(index, { path: event.target.value })
                    }
                  />
                </label>
              ) : (
                <p className="font-medium">{path} must agree</p>
              )}
              <p className="text-muted-foreground">
                Different values prevent merging, regardless of score.{" "}
                {rule.required === true
                  ? "Missing values also prevent merging."
                  : "Missing values do not block a match."}
              </p>
              {onChange && (
                <label className="flex gap-2">
                  <input
                    type="checkbox"
                    checked={rule.required === true}
                    onChange={(event) =>
                      update(index, { required: event.target.checked })
                    }
                  />
                  Require a value on both records
                </label>
              )}
              <p>
                Normalization:{" "}
                {String(rule.normalization ?? "text").replaceAll("_", " ")}
                {rule.blocking === true
                  ? " · Also limits candidate search"
                  : ""}
              </p>
              {aliases.map(([from, to], aliasIndex) => (
                <div key={aliasIndex} className="flex items-center gap-2">
                  {onChange ? (
                    <>
                      <Input
                        aria-label={`Rule ${index + 1} equivalent value ${aliasIndex + 1}`}
                        value={from}
                        onChange={(event) => {
                          if (
                            aliases.some(
                              ([key], i) =>
                                i !== aliasIndex && key === event.target.value,
                            )
                          ) {
                            setAliasError(
                              "That equivalent value already exists. Choose a different value.",
                            );
                            return;
                          }
                          setAliasError(null);
                          const next = aliases.map((pair, i) =>
                            i === aliasIndex
                              ? [event.target.value, pair[1]]
                              : pair,
                          );
                          update(index, {
                            value_aliases: Object.fromEntries(next),
                          });
                        }}
                      />
                      <span>→</span>
                      <Input
                        aria-label={`Rule ${index + 1} normalized value ${aliasIndex + 1}`}
                        value={to}
                        onChange={(event) =>
                          update(index, {
                            value_aliases: {
                              ...(rule.value_aliases as object),
                              [from]: event.target.value,
                            },
                          })
                        }
                      />
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          update(index, {
                            value_aliases: Object.fromEntries(
                              aliases.filter((_, i) => i !== aliasIndex),
                            ),
                          })
                        }
                      >
                        Remove value
                      </Button>
                    </>
                  ) : (
                    <span>
                      {from} → {to}
                    </span>
                  )}
                </div>
              ))}
              {onChange && (
                <div className="flex gap-2">
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={aliases.some(([key]) => !key)}
                    onClick={() =>
                      update(index, {
                        value_aliases: {
                          ...(rule.value_aliases as object),
                          "": "",
                        },
                      })
                    }
                  >
                    Add equivalent value
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() =>
                      onChange(rules.filter((_, i) => i !== index))
                    }
                  >
                    Remove rule
                  </Button>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
