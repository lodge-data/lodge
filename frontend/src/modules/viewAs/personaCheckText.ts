import { defineSourceText as i18nT } from "@/lib/i18n";
import type { Expectation } from "./checksApi";

/** The kind of record a group key names, singular or plural by count. */
export type KindOf = (key: string, count: number) => string;

export function expectText(expectation: Expectation): string {
  switch (expectation.expect) {
    case "none":
      return i18nT("opens none");
    case "all":
      return i18nT("opens all");
    case "at_most":
      return i18nT("opens at most {max}", { max: expectation.max ?? 0 });
    default:
      return i18nT("opens some");
  }
}

/** "Adair Burke (Section lead)" read as a name and a role. */
export function splitPersona(label: string): { name: string; role?: string } {
  const match = /^(.*\S)\s*\(([^()]+)\)$/.exec(label.trim());
  return match ? { name: match[1], role: match[2] } : { name: label };
}

export function initials(name: string): string {
  const letters = name
    .split(/\s+/)
    .filter((word) => /\p{L}/u.test(word))
    .slice(0, 2)
    .map((word) => [...word.replace(/^[^\p{L}]+/u, "")][0] ?? "");
  return letters.join("").toUpperCase() || "?";
}
