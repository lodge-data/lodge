/**
 * The installer's answers to an update preview (docs/architecture/app-templates.md,
 * "Updating an installed app"): the sockets new in the version, and one
 * answer for every conflict. Nothing here guesses an answer; a conflict stays
 * open until the installer picks a side or writes the file.
 */

import { defineSourceText, defineText, type LocalizedText } from "@/lib/i18n";

import type {
  AppTemplateUpdateApply,
  AppTemplateUpdatePreview,
  AppTemplateUpdateRequest,
  DefinitionChangeItem,
  DependencyChangeItem,
  FileAnswer,
  FileChangeItem,
  UpdateChoice,
} from "./api";
import {
  ANY_RECORD_TYPE,
  buildInstallRequest,
  initialChoices,
  type BindingChoices,
  type SocketChoice,
  type TargetOntology,
} from "./bindingForm";

// ---------------------------------------------------------------------------
// New sockets

export function hasNewSockets(preview: AppTemplateUpdatePreview): boolean {
  return (
    preview.new_sockets.entity_types.length > 0 ||
    preview.new_sockets.relationship_types.length > 0
  );
}

/** Ends of the new links that an earlier version already bound: each is
 *  fixed to the installer's type, or left empty when that end was. */
export function establishedEnds(
  preview: AppTemplateUpdatePreview,
): Record<string, SocketChoice> {
  const fresh = new Set(preview.new_sockets.entity_types.map((s) => s.name));
  const fixed: Record<string, SocketChoice> = {};
  for (const link of preview.new_sockets.relationship_types) {
    const ends: [string, string | null][] = [
      [link.from_entity_type, link.resolved_from],
      [link.to_entity_type, link.resolved_to],
    ];
    for (const [end, resolved] of ends) {
      if (fresh.has(end) || end === ANY_RECORD_TYPE) continue;
      fixed[end] = resolved
        ? { kind: "bind", target: resolved }
        : { kind: "skip" };
    }
  }
  return fixed;
}

/** Titles for the established ends: the installer's own type name. */
export function establishedEndTitles(
  preview: AppTemplateUpdatePreview,
): Record<string, string> {
  return Object.fromEntries(
    Object.entries(establishedEnds(preview)).map(([end, choice]) => [
      end,
      choice.kind === "bind" ? choice.target : end,
    ]),
  );
}

export function initialUpdateChoices(
  preview: AppTemplateUpdatePreview,
  ontology: TargetOntology,
): BindingChoices {
  return initialChoices(
    preview.new_sockets,
    ontology,
    establishedEnds(preview),
  );
}

export function updateRequest(
  preview: AppTemplateUpdatePreview,
  choices: BindingChoices | null,
): AppTemplateUpdateRequest {
  const sockets = choices
    ? buildInstallRequest(preview.new_sockets, choices)
    : { entity_types: {}, relationship_types: {} };
  return { to_version: preview.to_version, ...sockets };
}

// ---------------------------------------------------------------------------
// Conflicts

export interface ConflictAnswers {
  files: Record<string, FileAnswer>;
  dependencies: Record<string, UpdateChoice>;
  definitions: Record<string, UpdateChoice>;
}

export const NO_ANSWERS: ConflictAnswers = {
  files: {},
  dependencies: {},
  definitions: {},
};

const MARKER = /^(<{7} |={7}$|>{7} )/m;

/** A conflict marker line the server wrote and the installer has not removed. */
export function hasConflictMarkers(text: string): boolean {
  return MARKER.test(text);
}

export function fileConflicts(
  preview: AppTemplateUpdatePreview,
): FileChangeItem[] {
  return preview.files.filter((file) => file.status === "conflict");
}

export function dependencyConflicts(
  preview: AppTemplateUpdatePreview,
): DependencyChangeItem[] {
  return preview.dependencies.filter((item) => item.status === "conflict");
}

export function definitionConflicts(
  preview: AppTemplateUpdatePreview,
): DefinitionChangeItem[] {
  return preview.definitions.filter((item) => item.action === "conflict");
}

/** A file answer taking one side whole: its text, or deleting the file
 *  when that side has none. */
export function sideAnswer(
  file: FileChangeItem,
  side: UpdateChoice,
): FileAnswer {
  const text = side === "yours" ? file.ours : file.theirs;
  return text === null ? { delete: true } : { content: text };
}

/** Which side a file answer equals, if it is one side whole. */
export function answerSide(
  file: FileChangeItem,
  answer: FileAnswer | undefined,
): UpdateChoice | "edited" | null {
  if (!answer) return null;
  for (const side of ["yours", "template"] as const) {
    const whole = sideAnswer(file, side);
    if (
      "delete" in whole
        ? "delete" in answer
        : "content" in answer && answer.content === whole.content
    ) {
      return side;
    }
  }
  return "edited";
}

/** Paths, packages and definition names still without a valid answer. */
export function openConflicts(
  preview: AppTemplateUpdatePreview,
  answers: ConflictAnswers,
): string[] {
  const open: string[] = [];
  for (const file of fileConflicts(preview)) {
    const answer = answers.files[file.path];
    if (
      !answer ||
      ("content" in answer && hasConflictMarkers(answer.content))
    ) {
      open.push(file.path);
    }
  }
  for (const dependency of dependencyConflicts(preview)) {
    if (!answers.dependencies[dependency.name]) open.push(dependency.name);
  }
  for (const item of definitionConflicts(preview)) {
    if (!answers.definitions[item.source_id]) open.push(item.name);
  }
  return open;
}

/** The apply body: the preview's request and digest with every answer. */
export function buildApply(
  preview: AppTemplateUpdatePreview,
  request: AppTemplateUpdateRequest,
  answers: ConflictAnswers,
): AppTemplateUpdateApply {
  const open = openConflicts(preview, answers);
  if (open.length > 0) {
    throw new Error(
      defineSourceText("Resolve every conflict first: {value0}", {
        value0: open.join(", "),
      }),
    );
  }
  return {
    ...request,
    to_version: preview.to_version,
    digest: preview.digest,
    files: answers.files,
    dependencies: answers.dependencies,
    definitions: answers.definitions,
  };
}

// ---------------------------------------------------------------------------
// Reading an action conflict

const ACTION_FIELDS: [string, LocalizedText][] = [
  ["display_name", defineText("Name")],
  ["description", defineText("Description")],
  ["parameter_schema", defineText("Inputs")],
  ["allowed_source_states", defineText("Runs from statuses")],
  ["resulting_state", defineText("Moves to status")],
  ["approval_policy", defineText("Approval")],
  ["side_effect_kind", defineText("Side effect")],
  ["execution_adapter", defineText("Runs through")],
  ["adapter_config", defineText("Adapter settings")],
  ["effect_schema", defineText("Effects")],
];

export interface FieldDifference {
  field: string;
  label: LocalizedText;
  /** ``null`` when the field is empty on that side. */
  yours: string | null;
  template: string | null;
  /** Both read the same in words; the difference is in the settings. */
  detailOnly: boolean;
}

function names(value: unknown): string[] {
  return value && typeof value === "object" && !Array.isArray(value)
    ? Object.keys(value as Record<string, unknown>).sort()
    : [];
}

/** One field read as words: names, lists and counts, never raw JSON.
 *  ``null`` for an empty field. */
function plainValue(field: string, value: unknown): string | null {
  if (value === null || value === undefined || value === "") return null;
  if (field === "parameter_schema") {
    const inputs = names((value as { properties?: unknown }).properties);
    return inputs.length > 0 ? inputs.join(", ") : null;
  }
  if (field === "effect_schema") {
    const effects = (value as { effects?: { kind?: string }[] }).effects ?? [];
    return effects.length > 0
      ? effects
          .map((effect) => (effect.kind ?? "").replaceAll("_", " "))
          .join(", ")
      : null;
  }
  if (Array.isArray(value)) return value.length > 0 ? value.join(", ") : null;
  if (typeof value === "object") {
    const keys = names(value);
    return keys.length > 0 ? keys.join(", ") : null;
  }
  return String(value);
}

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
}

/** The fields where the installer's action and the template's differ. */
export function definitionDifferences(
  item: DefinitionChangeItem,
): FieldDifference[] {
  const yours = item.yours ?? {};
  const template = item.template ?? {};
  return ACTION_FIELDS.filter(
    ([field]) => !same(yours[field], template[field]),
  ).map(([field, label]) => {
    const mine = plainValue(field, yours[field]);
    const theirs = plainValue(field, template[field]);
    return {
      field,
      label,
      yours: mine,
      template: theirs,
      detailOnly: mine === theirs,
    };
  });
}
