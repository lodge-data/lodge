import { useI18n } from "@/lib/i18n";

import { installableScreenshotUrl, type AppTemplate } from "./api";
import { TemplateCover } from "./TemplateCover";
import { TemplatePublisher } from "./TemplatePublisher";

/** A template's store card: cover screenshot, name, publisher, description.
 *  Picking it opens the template's listing. */
export function TemplateCard({
  projectId,
  template,
  onPick,
}: {
  projectId: string;
  template: AppTemplate;
  onPick: (template: AppTemplate) => void;
}) {
  const { t: i18nT } = useI18n();
  const cover = template.screenshots[0];
  return (
    <button
      type="button"
      data-testid={`app-template-${template.id}`}
      onClick={() => onPick(template)}
      className="flex size-full min-w-0 flex-col overflow-hidden rounded-lg border border-border bg-card text-left transition-colors hover:border-foreground/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <TemplateCover
        src={
          cover
            ? installableScreenshotUrl(template.id, cover.id, projectId)
            : null
        }
        name={template.name}
        alt={i18nT("Screenshot of {value0}", { value0: template.name })}
        className="border-b border-border"
      />
      <div className="flex min-w-0 flex-1 flex-col gap-1 p-3">
        <div className="break-words [overflow-wrap:anywhere] text-body font-medium">
          {template.name}
        </div>
        <TemplatePublisher template={template} />
        {template.description ? (
          <p className="line-clamp-2 break-words [overflow-wrap:anywhere] text-label text-muted-foreground">
            {template.description}
          </p>
        ) : null}
      </div>
    </button>
  );
}

/** Store cards in a grid sized to its container, so it fits a split pane. */
export function TemplateCardGrid({
  projectId,
  templates,
  onPick,
  className,
}: {
  projectId: string;
  templates: readonly AppTemplate[];
  onPick: (template: AppTemplate) => void;
  className?: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className={`@container min-w-0 ${className ?? ""}`}>
      <ul
        className="grid grid-cols-1 gap-3 p-0.5 @[520px]:grid-cols-2 @[900px]:grid-cols-3 @[1240px]:grid-cols-4"
        aria-label={i18nT("App templates")}
      >
        {templates.map((template) => (
          <li key={template.id} className="min-w-0">
            <TemplateCard
              projectId={projectId}
              template={template}
              onPick={onPick}
            />
          </li>
        ))}
      </ul>
    </div>
  );
}
