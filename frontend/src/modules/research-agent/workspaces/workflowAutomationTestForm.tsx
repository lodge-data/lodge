/* eslint-disable react-refresh/only-export-components -- compact form controls and their pure value helpers share one focused module. */
import type { ChangeEventHandler } from "react";
import { IconChevronDown } from "@tabler/icons-react";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineTestAssertion,
} from "@/modules/pipelines/api";
import { defineText, sourceText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";

export function TestSelect({
  value,
  label,
  options,
  onChange,
}: {
  value: string;
  label: LocalizedText;
  options: Array<{ value: string; label: LocalizedText }>;
  onChange: ChangeEventHandler<HTMLSelectElement>;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="relative min-w-0">
      <select
        className="h-9 w-full appearance-none truncate border border-input bg-background py-1 pl-2 pr-8 text-xs text-foreground outline-none focus:border-ring focus:ring-1 focus:ring-ring"
        value={value}
        aria-label={i18nT(label)}
        onChange={onChange}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {i18nT(option.label)}
          </option>
        ))}
      </select>
      <IconChevronDown className="pointer-events-none absolute right-2 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
    </div>
  );
}

export function newAssertion(
  definition: ManagedPipelineDefinition,
): ManagedPipelineTestAssertion {
  return {
    id: `outcome_${crypto.randomUUID().slice(0, 8)}`,
    label: sourceText(defineText("Describe the business outcome")),
    node_key: definition.nodes[0]?.node_key ?? "",
    metric: "status",
    operator: "equals",
    expected: "succeeded",
  };
}

export function replaceAssertion(
  items: ManagedPipelineTestAssertion[],
  index: number,
  next: ManagedPipelineTestAssertion,
) {
  return items.map((item, itemIndex) => (itemIndex === index ? next : item));
}

export function renamePayloadKey(
  payload: Record<string, unknown>,
  oldKey: string,
  newKey: string,
) {
  return Object.fromEntries(
    Object.entries(payload).map(([key, value]) => [
      key === oldKey ? newKey : key,
      value,
    ]),
  );
}

export function humanize(value: string) {
  return value
    .replaceAll("_", " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

export function isScalar(value: unknown) {
  return (
    value === null || ["string", "number", "boolean"].includes(typeof value)
  );
}

export function editableValue(value: unknown) {
  return isScalar(value) ? String(value ?? "") : "Structured value";
}

export function displayValue(value: unknown) {
  return isScalar(value) ? String(value ?? "—") : "Structured event data";
}

export function numericOrText(value: string): string | number {
  return value.trim() !== "" && Number.isFinite(Number(value))
    ? Number(value)
    : value;
}

export function formatExpectation(assertion: ManagedPipelineTestAssertion) {
  const operator =
    assertion.operator === "equals"
      ? ""
      : assertion.operator === "at_least"
        ? "at least "
        : "at most ";
  return `${operator}${String(assertion.expected)}`;
}
