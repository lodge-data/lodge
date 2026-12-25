import { SuggestedInput } from "./SuggestedInput";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { useState } from "react";
import { IconX } from "@tabler/icons-react";
import { cn } from "@/lib/utils";
import { fieldClass } from "@/components/ui/field";

type Scalar = string | number | boolean;
type Kind = "string" | "number" | "boolean";

const shown = (value: Scalar) =>
  value === "" ? i18nT("(empty)") : String(value);

/**
 * Chip-style token input. Existing values show as removable chips and a
 * single inline input adds the next one (Enter, comma or leaving the field).
 */
export function ScalarValues({
  values,
  onChange,
  single = false,
  textOnly = false,
  label = i18nT("Value"),
  suggestions = [],
}: {
  values: Scalar[];
  onChange: (values: Scalar[]) => void;
  single?: boolean;
  textOnly?: boolean;
  label?: string;
  suggestions?: Scalar[];
}) {
  const [kind, setKind] = useState<Kind>("string");
  const [raw, setRaw] = useState("");
  const full = single && values.length > 0;
  const add = (text: string, as: Kind = kind) => {
    if (as === "boolean") {
      onChange([...values, text === "true"]);
      return;
    }
    const trimmed = text.trim();
    if (!trimmed) return;
    if (as === "number") {
      if (!Number.isFinite(Number(trimmed))) return;
      onChange([...values, Number(trimmed)]);
    } else onChange([...values, trimmed]);
    setRaw("");
  };
  const addText = (text: string) => {
    if (kind !== "string" || single) return add(text);
    const parts = text
      .split(",")
      .map((part) => part.trim())
      .filter(Boolean);
    if (parts.length === 0) return;
    onChange([...values, ...parts]);
    setRaw("");
  };
  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5 rounded-lg border border-input bg-background px-1.5 py-1 focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/40">
      {values.map((value, index) => (
        <span
          key={`${index}-${String(value)}`}
          className="inline-flex max-w-full items-center gap-1 rounded-lg bg-muted py-0.5 pr-0.5 pl-2 text-label"
        >
          <span className="truncate">{shown(value)}</span>
          {typeof value !== "string" && (
            <span className="text-caption text-muted-foreground">
              {typeof value === "number" ? i18nT("number") : i18nT("flag")}
            </span>
          )}
          <button
            type="button"
            aria-label={i18nT("Remove {value}", { value: shown(value) })}
            className="rounded p-0.5 text-muted-foreground hover:bg-background hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none"
            onClick={() => onChange(values.filter((_, i) => i !== index))}
          >
            <IconX size={12} />
          </button>
        </span>
      ))}
      {!full && (
        <>
          {!textOnly && (
            <select
              aria-label={i18nT("{label} type", { label })}
              className="h-6 rounded bg-transparent px-1 text-xs text-muted-foreground outline-none hover:text-foreground"
              value={kind}
              onChange={(event) => {
                setKind(event.target.value as Kind);
                setRaw("");
              }}
            >
              <option value="string">{i18nT("Text")}</option>
              <option value="number">{i18nT("Number")}</option>
              <option value="boolean">{i18nT("True / false")}</option>
            </select>
          )}
          {kind === "boolean" ? (
            <>
              <button
                type="button"
                className="h-6 rounded px-2 text-xs font-medium text-primary hover:bg-primary/8"
                onClick={() => add("true")}
              >
                {i18nT("Add true")}
              </button>
              <button
                type="button"
                className="h-6 rounded px-2 text-xs font-medium text-primary hover:bg-primary/8"
                onClick={() => add("false")}
              >
                {i18nT("Add false")}
              </button>
            </>
          ) : (
            <SuggestedInput
              onPick={(text) => {
                const value = suggestions.find((item) => String(item) === text);
                if (value !== undefined) {
                  onChange([...values, value]);
                  setRaw("");
                }
              }}
              choices={suggestions
                .filter((item) => !values.includes(item))
                .map((item) => ({ id: String(item), name: String(item) }))}
              aria-label={label}
              className={cn(
                fieldClass,
                "h-6 min-w-24 flex-1 border-0 bg-transparent px-1 shadow-none focus-visible:ring-0",
              )}
              type={kind === "number" ? "number" : "text"}
              step="any"
              placeholder={
                values.length === 0
                  ? i18nT("Type a value and press Enter")
                  : i18nT("Add another")
              }
              value={raw}
              onValueChange={(next) => {
                if (kind === "string" && !single && next.includes(","))
                  addText(next);
                else setRaw(next);
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  addText(raw);
                } else if (
                  event.key === "Backspace" &&
                  raw === "" &&
                  values.length > 0
                )
                  onChange(values.slice(0, -1));
              }}
              onBlur={() => addText(raw)}
            />
          )}
        </>
      )}
    </div>
  );
}
