import { IconCheck } from "@tabler/icons-react";

import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type { LinkKindChoice } from "./linkRecordModel";

interface LinkKindOptions {
  choices: LinkKindChoice[];
  canReadOther: (choice: LinkKindChoice) => boolean;
  projectName: (id: string) => string;
  loading: boolean;
  error: string | null;
}

/** Step one of "Link to record": the link kinds this record can take part in. */
export function LinkKindList({
  recordType,
  options,
  selected,
  onSelect,
}: {
  recordType: string;
  options: LinkKindOptions;
  selected: LinkKindChoice | null;
  onSelect: (choice: LinkKindChoice) => void;
}) {
  const { t: i18nT } = useI18n();
  if (options.loading) {
    return (
      <div
        role="status"
        className="space-y-2"
        aria-label={i18nT("Loading link kinds")}
      >
        {[0, 1, 2].map((index) => (
          <Skeleton key={index} className="h-12" />
        ))}
      </div>
    );
  }
  if (options.error) {
    return (
      <p className="text-sm text-destructive" role="alert">
        {i18nT("Link kinds could not be loaded: {error}", { error: options.error })}
      </p>
    );
  }
  if (options.choices.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        {i18nT(
          "No link kind in this project has a {kind} side. Create one in Blueprint under Links.",
          { kind: recordType },
        )}
      </p>
    );
  }
  return (
    <div role="radiogroup" aria-label={i18nT("Link kind")} className="space-y-1.5">
      {options.choices.map((choice) => {
        const readable = options.canReadOther(choice);
        const active = selected?.key === choice.key;
        const project = options.projectName(choice.otherProjectId);
        return (
          <button
            key={choice.key}
            type="button"
            role="radio"
            aria-checked={active}
            disabled={!readable}
            onClick={() => onSelect(choice)}
            className={cn(
              "flex w-full items-start gap-2 border border-border px-3 py-2 text-left text-sm hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-60",
              active && "selection-glass",
            )}
          >
            <span className="min-w-0 flex-1 space-y-0.5">
              <span className="block break-words font-medium">
                {choice.linkType.display_name || choice.linkType.name}
              </span>
              <span className="block break-words text-xs text-muted-foreground">
                {directionSentence(choice, project, i18nT)}
              </span>
              {!readable ? (
                <span className="block text-xs text-destructive">
                  {i18nT("You cannot read records in that project.")}
                </span>
              ) : null}
            </span>
            {active ? <IconCheck className="size-4 shrink-0" aria-hidden /> : null}
          </button>
        );
      })}
    </div>
  );
}

/** How this record and the other side relate, as one sentence. */
function directionSentence(
  choice: LinkKindChoice,
  project: string,
  i18nT: ReturnType<typeof useI18n>["t"],
): string {
  const kind = choice.otherEntityType;
  if (choice.role === "from") {
    return kind === "*"
      ? i18nT("This record links to any record in {project}.", { project })
      : i18nT("This record links to a {kind} in {project}.", { kind, project });
  }
  return kind === "*"
    ? i18nT("Any record in {project} links to this record.", { project })
    : i18nT("A {kind} in {project} links to this record.", { kind, project });
}
