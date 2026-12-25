import type { ConnectorFieldSchema } from "@/api/types";

/** Mirrors the backend: only None, "" and [] mean "no limit". False, 0 and
 *  {} are real limits, unlike the setup form's `isEmptyFormValue`. */
export function isSet(value: unknown): boolean {
  return !(
    value === null ||
    value === undefined ||
    value === "" ||
    (Array.isArray(value) && value.length === 0)
  );
}

/** A choice from a fixed list reads as words ("game_team_stats" → "game team stats"). */
export function choiceWords(value: string, field: ConnectorFieldSchema | undefined): string {
  const choices = field?.enum ?? field?.items?.enum;
  return choices?.includes(value) && /^[a-z0-9_]+$/.test(value) ? value.replace(/_/g, " ") : value;
}
