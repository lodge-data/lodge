/**
 * What an update changes, apart from its conflicts: the installer's types,
 * the actions and other definitions, the app's files and packages. Each line
 * says whether the update makes the change or only lists it for review.
 */

import { Badge } from "@/components/ui/badge";
import { GroupLabel } from "@/components/ui/group-label";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";

import type {
  AppTemplateUpdatePreview,
  DefinitionChangeItem,
  DependencyChangeItem,
  FileChangeItem,
} from "./api";
import { needsFitKindLabel } from "./installReport";
import { MissingList, ROW_LIST as LIST } from "./MissingList";

type Tone = "default" | "secondary" | "outline";

const DEFINITION_ACTION: Record<
  Exclude<DefinitionChangeItem["action"], "conflict">,
  [LocalizedText, Tone]
> = {
  install: [defineText("Adds"), "default"],
  update: [defineText("Updates"), "default"],
  needs_fit: [defineText("Needs fitting"), "outline"],
  review: [defineText("For review"), "secondary"],
};

const FILE_STATUS: Record<
  Exclude<FileChangeItem["status"], "conflict">,
  LocalizedText
> = {
  added: defineText("New"),
  updated: defineText("Updated"),
  merged: defineText("Merged with your edits"),
  removed: defineText("Removed"),
};

const DEPENDENCY_STATUS: Record<
  Exclude<DependencyChangeItem["status"], "conflict">,
  LocalizedText
> = {
  added: defineText("New"),
  updated: defineText("Updated"),
  removed: defineText("Removed"),
};

const ROW = "flex min-w-0 items-start justify-between gap-3 px-3 py-1.5";

function Section({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="flex flex-col gap-1.5">
      <GroupLabel className="px-0">{title}</GroupLabel>
      <ul className={LIST}>{children}</ul>
    </section>
  );
}

export function UpdateChanges({
  preview,
}: {
  preview: AppTemplateUpdatePreview;
}) {
  const { t: i18nT } = useI18n();
  const definitions = preview.definitions.filter(
    (item) => item.action !== "conflict",
  );
  const files = preview.files.filter((file) => file.status !== "conflict");
  const dependencies = preview.dependencies.filter(
    (item) => item.status !== "conflict",
  );
  return (
    <div className="flex flex-col gap-4" data-testid="update-changes">
      {preview.type_changes.length > 0 ? (
        <Section title={i18nT("Your record and link types")}>
          {preview.type_changes.map((change, index) => (
            <li key={`${change.socket}:${index}`} className={ROW}>
              <span className="min-w-0 break-words text-body">
                {change.summary}
              </span>
              <Badge
                variant={change.action === "apply" ? "default" : "secondary"}
              >
                {change.action === "apply"
                  ? i18nT("Applies")
                  : i18nT("For review")}
              </Badge>
            </li>
          ))}
        </Section>
      ) : null}
      {definitions.length > 0 ? (
        <Section title={i18nT("Actions and automations")}>
          {definitions.map((item) => {
            const [label, tone] =
              DEFINITION_ACTION[item.action as keyof typeof DEFINITION_ACTION];
            return (
              <li key={item.source_id} className={ROW}>
                <div className="min-w-0">
                  <div className="break-words text-body">
                    <span className="text-muted-foreground">
                      {i18nT(needsFitKindLabel(item.kind))}
                    </span>{" "}
                    <span className="font-medium">{item.name}</span>
                  </div>
                  <div className="break-words text-label text-muted-foreground">
                    {item.summary}
                  </div>
                  <MissingList missing={item.missing} />
                </div>
                <Badge variant={tone}>{i18nT(label)}</Badge>
              </li>
            );
          })}
        </Section>
      ) : null}
      {files.length > 0 ? (
        <Section title={i18nT("App files")}>
          {files.map((file) => (
            <li key={file.path} className={ROW}>
              <span className="min-w-0 break-all font-mono text-label">
                {file.path}
              </span>
              <span className="shrink-0 text-label text-muted-foreground">
                {i18nT(FILE_STATUS[file.status as keyof typeof FILE_STATUS])}
              </span>
            </li>
          ))}
        </Section>
      ) : null}
      {dependencies.length > 0 ? (
        <Section title={i18nT("Packages")}>
          {dependencies.map((item) => (
            <li key={item.name} className={ROW}>
              <span className="min-w-0 break-all font-mono text-label">
                {item.result ? `${item.name} ${item.result}` : item.name}
              </span>
              <span className="shrink-0 text-label text-muted-foreground">
                {i18nT(
                  DEPENDENCY_STATUS[
                    item.status as keyof typeof DEPENDENCY_STATUS
                  ],
                )}
              </span>
            </li>
          ))}
        </Section>
      ) : null}
    </div>
  );
}
