import { useState, type ReactNode } from "react";

import { GroupLabel } from "@/components/ui/group-label";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

import {
  installableScreenshotUrl,
  type AppTemplate,
  type TemplateContents,
} from "./api";
import { NameList } from "./NameList";
import { TemplateCover } from "./TemplateCover";
import { TemplatePublisher } from "./TemplatePublisher";

const PUBLISHED_DATE = { dateStyle: "medium" } as const;

/**
 * A template's store listing: its screenshots, what it is for, what it asks
 * the installer to connect, what it adds to the project, and how installing
 * works. Everything here comes from the catalog entry, so it opens instantly.
 */
export function TemplateDetail({
  projectId,
  template,
}: {
  projectId: string;
  template: AppTemplate;
}) {
  const { t: i18nT, formatDateTime } = useI18n();
  return (
    <div
      className="flex max-h-[65vh] min-w-0 flex-col gap-5 overflow-y-auto pr-1"
      data-testid="app-template-detail"
    >
      <ScreenshotGallery projectId={projectId} template={template} />
      <div className="flex min-w-0 flex-col gap-1">
        <TemplatePublisher template={template} />
        <span className="text-caption text-muted-foreground">
          {i18nT("Published {value0}", {
            value0: formatDateTime(template.published_at, PUBLISHED_DATE),
          })}
        </span>
        {template.description ? (
          <p className="mt-1 whitespace-pre-wrap break-words [overflow-wrap:anywhere] text-body">
            {template.description}
          </p>
        ) : null}
      </div>
      <div className="grid min-w-0 grid-cols-1 gap-5 sm:grid-cols-2">
        <Section title={i18nT("What you connect")}>
          <ConnectList template={template} />
        </Section>
        <Section title={i18nT("What it adds to your project")}>
          <ContentsList contents={template.contents} />
        </Section>
      </div>
      <Section title={i18nT("How installing works")}>
        <ol className="flex list-decimal flex-col gap-1 pl-5 text-label text-muted-foreground">
          <li>
            {i18nT(
              "Match each record and link type to one of yours, add it as new, or leave it out.",
            )}
          </li>
          <li>
            {i18nT(
              "Lodge adds an editable copy of the app and its actions to this project. Your records stay where they are, and nothing is copied from the publisher.",
            )}
          </li>
          <li>
            {i18nT(
              "Open the app, and the agent fits whatever is left to your project.",
            )}
          </li>
        </ol>
      </Section>
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex min-w-0 flex-col gap-2">
      <GroupLabel>{title}</GroupLabel>
      {children}
    </section>
  );
}

function ScreenshotGallery({
  projectId,
  template,
}: {
  projectId: string;
  template: AppTemplate;
}) {
  const { t: i18nT } = useI18n();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const shots = template.screenshots;
  const selected = shots.find((shot) => shot.id === selectedId) ?? shots[0];
  const url = (id: string) =>
    installableScreenshotUrl(template.id, id, projectId);
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <TemplateCover
        src={selected ? url(selected.id) : null}
        name={template.name}
        alt={i18nT("Screenshot {value0} of {value1}", {
          value0: selected ? shots.indexOf(selected) + 1 : 0,
          value1: template.name,
        })}
        className="rounded-lg border border-border"
      />
      {shots.length > 1 ? (
        <div
          className="flex min-w-0 gap-2 overflow-x-auto pb-1"
          role="group"
          aria-label={i18nT("Screenshots")}
        >
          {shots.map((shot, index) => (
            <button
              key={shot.id}
              type="button"
              aria-pressed={shot.id === selected?.id}
              aria-label={i18nT("Show screenshot {value0}", {
                value0: index + 1,
              })}
              onClick={() => setSelectedId(shot.id)}
              className={cn(
                "w-24 shrink-0 overflow-hidden rounded-md border transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                shot.id === selected?.id
                  ? "border-foreground"
                  : "border-border hover:border-foreground/40",
              )}
            >
              <TemplateCover src={url(shot.id)} name={template.name} alt="" />
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function ConnectList({ template }: { template: AppTemplate }) {
  const { t: i18nT } = useI18n();
  const displayName = new Map(
    template.entity_types.map((socket) => [socket.name, socket.display_name]),
  );
  if (
    template.entity_types.length === 0 &&
    template.relationship_types.length === 0
  ) {
    return (
      <p className="text-label text-muted-foreground">
        {i18nT("Nothing. It installs as is.")}
      </p>
    );
  }
  return (
    <ul className="flex flex-col gap-2">
      {template.entity_types.map((socket) => (
        <li key={`entity:${socket.name}`} className="flex min-w-0 flex-col">
          <span className="break-words [overflow-wrap:anywhere] text-body font-medium">
            {socket.display_name}
          </span>
          {socket.description ? (
            <span className="break-words [overflow-wrap:anywhere] text-label text-muted-foreground">
              {socket.description}
            </span>
          ) : null}
          {socket.states.length > 0 ? (
            <span className="text-label text-muted-foreground">
              <NameList lead={i18nT("Statuses:")} names={socket.states} />
            </span>
          ) : null}
        </li>
      ))}
      {template.relationship_types.map((socket) => (
        <li
          key={`relationship:${socket.name}`}
          className="flex min-w-0 flex-col"
        >
          <span className="break-words [overflow-wrap:anywhere] text-body font-medium">
            {socket.display_name}
          </span>
          <span className="break-words [overflow-wrap:anywhere] text-label text-muted-foreground">
            {i18nT("Links {value0} to {value1}", {
              value0:
                displayName.get(socket.from_entity_type) ??
                socket.from_entity_type,
              value1:
                displayName.get(socket.to_entity_type) ?? socket.to_entity_type,
            })}
          </span>
        </li>
      ))}
    </ul>
  );
}

function ContentsList({ contents }: { contents: TemplateContents }) {
  const { t: i18nT } = useI18n();
  const groups: Array<[string, string[]]> = [
    [i18nT("Actions:"), contents.operation_types],
    [i18nT("Rules:"), contents.rules],
    [i18nT("Automations:"), contents.pipelines],
    [i18nT("Agent tasks:"), contents.agent_tasks],
    [i18nT("Functions:"), contents.functions],
    [i18nT("Connections, without credentials:"), contents.connectors],
  ];
  return (
    <ul className="flex flex-col gap-1 text-label text-muted-foreground">
      <li className="text-body text-foreground">{i18nT("The app")}</li>
      {groups
        .filter(([, names]) => names.length > 0)
        .map(([lead, names]) => (
          <li key={lead} className="break-words [overflow-wrap:anywhere]">
            <NameList lead={lead} names={names} />
          </li>
        ))}
    </ul>
  );
}
