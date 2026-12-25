import type { ReactNode } from "react";

import type { ConnectorFieldSchema } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";

import { titleFor } from "@/modules/admin/connectors/schemaForm/schemaUtils";

import { choiceWords, isSet } from "./settingWords";

/** Any stored value in words: lists by name, nested settings as lines. */
export function SettingValue({
  value,
  labels,
  field,
}: {
  value: unknown;
  labels: Record<string, string>;
  field?: ConnectorFieldSchema;
}): ReactNode {
  if (typeof value === "boolean") return value ? defineSourceText("Yes") : defineSourceText("No");
  if (Array.isArray(value))
    return value.map((item) => labels[String(item)] ?? choiceWords(String(item), field)).join(", ");
  if (value && typeof value === "object")
    return (
      <ul className="space-y-0.5">
        {Object.entries(value)
          .filter(([, inner]) => isSet(inner))
          .map(([key, inner]) => (
            <li key={key}>
              <span className="text-muted-foreground">{titleFor(labels[key] ?? key)}: </span>
              <SettingValue value={inner} labels={labels} />
            </li>
          ))}
      </ul>
    );
  return labels[String(value)] ?? choiceWords(String(value), field);
}
