/**
 * One resolver per conflict an update found: a file both sides changed, a
 * package both sides changed, and an action both sides changed. Each stays
 * open until the installer answers it; nothing is picked for them.
 */

import { fieldClass } from "@/components/ui/field";
import { GroupLabel } from "@/components/ui/group-label";
import { ToggleChip } from "@/components/ui/chip";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";
import { cn } from "@/lib/utils";

import type {
  AppTemplateUpdatePreview,
  DefinitionChangeItem,
  DependencyChangeItem,
  FileAnswer,
  FileChangeItem,
  FileConflictKind,
  UpdateChoice,
} from "./api";
import {
  answerSide,
  definitionConflicts,
  definitionDifferences,
  dependencyConflicts,
  fileConflicts,
  hasConflictMarkers,
  sideAnswer,
  type ConflictAnswers,
} from "./updateForm";
import { ROW_LIST } from "./MissingList";

const FILE_CONFLICT: Record<FileConflictKind, LocalizedText> = {
  both_changed: defineText("You and the template both changed the same lines."),
  both_added: defineText("You and the template both added this file."),
  you_deleted: defineText(
    "You deleted this file, and the template changed it.",
  ),
  template_deleted: defineText(
    "The template deleted this file, and you changed it.",
  ),
};

interface ChoiceOption<T extends string> {
  value: T;
  label: string;
}

function sideOptions(
  i18nT: ReturnType<typeof useI18n>["t"],
  templateLabel: string,
): ChoiceOption<UpdateChoice>[] {
  return [
    { value: "yours", label: i18nT("Keep yours") },
    {
      value: "template",
      label: i18nT("Take {value0}", { value0: templateLabel }),
    },
  ];
}

/** One side's value in an action conflict, in words. */
function DifferenceCell({
  value,
  detailOnly,
}: {
  value: string | null;
  detailOnly: boolean;
}) {
  const { t: i18nT } = useI18n();
  return (
    <td className="break-words py-0.5 pr-2">
      {value ?? i18nT("None")}
      {detailOnly ? (
        <span className="text-muted-foreground">
          {" "}
          {i18nT("(other settings)")}
        </span>
      ) : null}
    </td>
  );
}

function Choices<T extends string>({
  label,
  options,
  value,
  disabled,
  onChange,
}: {
  label: string;
  options: ChoiceOption<T>[];
  value: T | null;
  disabled: boolean;
  onChange: (value: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap gap-1.5">
      {options.map((option) => (
        <ToggleChip
          key={option.value}
          pressed={value === option.value}
          disabled={disabled}
          onToggle={() => onChange(option.value)}
        >
          {option.label}
        </ToggleChip>
      ))}
    </div>
  );
}

function FileConflict({
  file,
  templateLabel,
  answer,
  disabled,
  onAnswer,
}: {
  file: FileChangeItem;
  templateLabel: string;
  answer: FileAnswer | undefined;
  disabled: boolean;
  onAnswer: (answer: FileAnswer) => void;
}) {
  const { t: i18nT } = useI18n();
  const side = answerSide(file, answer);
  const deleted = answer !== undefined && "delete" in answer;
  const text =
    answer && "content" in answer ? answer.content : (file.result ?? "");
  const markers = !deleted && hasConflictMarkers(text);
  const choice: "yours" | "template" | "delete" | null =
    side === "yours" || side === "template" ? side : deleted ? "delete" : null;
  return (
    <li
      className="flex min-w-0 flex-col gap-2 px-3 py-2"
      data-testid={`update-file-conflict-${file.path}`}
    >
      <div className="min-w-0">
        <div className="break-all font-mono text-label font-medium">
          {file.path}
        </div>
        <div className="text-label text-muted-foreground">
          {file.conflict ? i18nT(FILE_CONFLICT[file.conflict]) : null}
        </div>
      </div>
      <Choices
        label={i18nT("Resolve {value0}", { value0: file.path })}
        value={choice}
        disabled={disabled}
        options={[
          ...sideOptions(i18nT, templateLabel),
          { value: "delete", label: i18nT("Delete the file") },
        ]}
        onChange={(value) =>
          onAnswer(
            value === "delete"
              ? { delete: true }
              : sideAnswer(file, value as UpdateChoice),
          )
        }
      />
      {deleted ? (
        <p className="text-label text-muted-foreground">
          {i18nT("The update deletes this file.")}
        </p>
      ) : (
        <>
          <textarea
            aria-label={i18nT("Resolved text of {value0}", {
              value0: file.path,
            })}
            className={cn(
              fieldClass,
              "h-48 resize-y whitespace-pre font-mono text-label",
            )}
            spellCheck={false}
            value={text}
            disabled={disabled}
            onChange={(event) => onAnswer({ content: event.target.value })}
          />
          <p
            className={cn(
              "text-label",
              markers ? "text-destructive" : "text-muted-foreground",
            )}
          >
            {markers
              ? i18nT(
                  "Edit the text between the <<<<<<< and >>>>>>> lines and remove the markers, or pick a side.",
                )
              : side === "edited"
                ? i18nT("Your edited text is written.")
                : i18nT("This side is written as shown.")}
          </p>
        </>
      )}
    </li>
  );
}

function DependencyConflict({
  dependency,
  templateLabel,
  answer,
  disabled,
  onAnswer,
}: {
  dependency: DependencyChangeItem;
  templateLabel: string;
  answer: UpdateChoice | undefined;
  disabled: boolean;
  onAnswer: (answer: UpdateChoice) => void;
}) {
  const { t: i18nT } = useI18n();
  const version = (value: string | null) => value ?? i18nT("removed");
  return (
    <li className="flex min-w-0 flex-wrap items-center justify-between gap-2 px-3 py-2">
      <div className="min-w-0">
        <div className="break-all font-mono text-label font-medium">
          {dependency.name}
        </div>
        <div className="text-label text-muted-foreground">
          {i18nT("Yours: {value0}. {value1}: {value2}.", {
            value0: version(dependency.ours),
            value1: templateLabel,
            value2: version(dependency.theirs),
          })}
        </div>
      </div>
      <Choices
        label={i18nT("Resolve package {value0}", { value0: dependency.name })}
        value={answer ?? null}
        disabled={disabled}
        options={sideOptions(i18nT, templateLabel)}
        onChange={onAnswer}
      />
    </li>
  );
}

function DefinitionConflict({
  item,
  templateLabel,
  answer,
  disabled,
  onAnswer,
}: {
  item: DefinitionChangeItem;
  templateLabel: string;
  answer: UpdateChoice | undefined;
  disabled: boolean;
  onAnswer: (answer: UpdateChoice) => void;
}) {
  const { t: i18nT } = useI18n();
  const differences = definitionDifferences(item);
  return (
    <li
      className="flex min-w-0 flex-col gap-2 px-3 py-2"
      data-testid={`update-definition-conflict-${item.name}`}
    >
      <div className="min-w-0">
        <div className="break-words text-body font-medium">{item.name}</div>
        <div className="text-label text-muted-foreground">{item.summary}</div>
      </div>
      {differences.length > 0 ? (
        <table className="w-full table-fixed text-label">
          <thead className="text-muted-foreground">
            <tr>
              <th className="w-1/4 py-0.5 text-left font-normal" />
              <th className="py-0.5 text-left font-normal">{i18nT("Yours")}</th>
              <th className="py-0.5 text-left font-normal">{templateLabel}</th>
            </tr>
          </thead>
          <tbody>
            {differences.map((difference) => (
              <tr key={difference.field} className="align-top">
                <th className="py-0.5 pr-2 text-left font-medium">
                  {i18nT(difference.label)}
                </th>
                <DifferenceCell
                  value={difference.yours}
                  detailOnly={difference.detailOnly}
                />
                <DifferenceCell
                  value={difference.template}
                  detailOnly={difference.detailOnly}
                />
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      <Choices
        label={i18nT("Resolve action {value0}", { value0: item.name })}
        value={answer ?? null}
        disabled={disabled}
        options={sideOptions(i18nT, templateLabel)}
        onChange={onAnswer}
      />
    </li>
  );
}

/** Every conflict of the preview, each with its resolver. */
export function UpdateConflicts({
  preview,
  answers,
  disabled,
  onChange,
}: {
  preview: AppTemplateUpdatePreview;
  answers: ConflictAnswers;
  disabled: boolean;
  onChange: (next: ConflictAnswers) => void;
}) {
  const { t: i18nT } = useI18n();
  const templateLabel = i18nT("version {value0}", {
    value0: preview.to_version,
  });
  const files = fileConflicts(preview);
  const dependencies = dependencyConflicts(preview);
  const definitions = definitionConflicts(preview);
  if (files.length + dependencies.length + definitions.length === 0) {
    return null;
  }
  const list = ROW_LIST;
  return (
    <section className="flex flex-col gap-3" data-testid="update-conflicts">
      <GroupLabel className="px-0">{i18nT("Conflicts to resolve")}</GroupLabel>
      {files.length > 0 ? (
        <ul className={list} aria-label={i18nT("Files")}>
          {files.map((file) => (
            <FileConflict
              key={file.path}
              file={file}
              templateLabel={templateLabel}
              answer={answers.files[file.path]}
              disabled={disabled}
              onAnswer={(answer) =>
                onChange({
                  ...answers,
                  files: { ...answers.files, [file.path]: answer },
                })
              }
            />
          ))}
        </ul>
      ) : null}
      {dependencies.length > 0 ? (
        <ul className={list} aria-label={i18nT("Packages")}>
          {dependencies.map((dependency) => (
            <DependencyConflict
              key={dependency.name}
              dependency={dependency}
              templateLabel={templateLabel}
              answer={answers.dependencies[dependency.name]}
              disabled={disabled}
              onAnswer={(answer) =>
                onChange({
                  ...answers,
                  dependencies: {
                    ...answers.dependencies,
                    [dependency.name]: answer,
                  },
                })
              }
            />
          ))}
        </ul>
      ) : null}
      {definitions.length > 0 ? (
        <ul className={list} aria-label={i18nT("Actions")}>
          {definitions.map((item) => (
            <DefinitionConflict
              key={item.source_id}
              item={item}
              templateLabel={templateLabel}
              answer={answers.definitions[item.source_id]}
              disabled={disabled}
              onAnswer={(answer) =>
                onChange({
                  ...answers,
                  definitions: {
                    ...answers.definitions,
                    [item.source_id]: answer,
                  },
                })
              }
            />
          ))}
        </ul>
      ) : null}
    </section>
  );
}
