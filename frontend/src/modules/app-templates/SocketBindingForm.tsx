import { fieldClass } from "@/components/ui/field";
import { GroupLabel } from "@/components/ui/group-label";
import { useI18n } from "@/lib/i18n";

import type {
  TemplateEntitySocket,
  TemplateRelationshipSocket,
} from "./api";
import {
  ANY_RECORD_TYPE,
  canAddEntitySocket,
  canAddRelationshipSocket,
  choiceFromValue,
  choiceValue,
  chooseEntity,
  chooseRelationship,
  compatibleEntityTargets,
  compatibleRelationshipTargets,
  linkEndState,
  type BindingChoices,
  type SocketTemplate,
  type SocketChoice,
  type TargetOntology,
} from "./bindingForm";
import { NameList } from "./NameList";

function EntitySummary({ socket }: { socket: TemplateEntitySocket }) {
  const { t: i18nT } = useI18n();
  if (socket.states.length > 0) {
    return <NameList lead={i18nT("Statuses:")} names={socket.states} />;
  }
  if (socket.properties.length > 0) {
    return <NameList lead={i18nT("Fields:")} names={socket.properties} />;
  }
  return <span>{socket.description ?? i18nT("No fields declared")}</span>;
}

function SocketRow({
  title,
  summary,
  select,
  hint,
}: {
  title: string;
  summary: React.ReactNode;
  select: React.ReactNode;
  hint?: string | null;
}) {
  return (
    <li className="grid grid-cols-1 items-center gap-x-3 gap-y-1 px-3 py-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,16rem)]">
      <div className="min-w-0">
        <div className="break-words [overflow-wrap:anywhere] text-body font-medium">
          {title}
        </div>
        <div className="break-words [overflow-wrap:anywhere] text-label text-muted-foreground">
          {summary}
        </div>
      </div>
      <div className="flex min-w-0 flex-col gap-0.5">
        {select}
        {hint ? (
          <span className="text-caption text-muted-foreground">{hint}</span>
        ) : null}
      </div>
    </li>
  );
}

/** One socket's answer: a project type to use, Add, or Leave empty. */
function SocketSelect({
  socketTitle,
  testId,
  value,
  disabled,
  targetsLabel,
  noTargetsLabel,
  targets,
  addLabel,
  canAdd,
  onChange,
}: {
  socketTitle: string;
  testId: string;
  value: string;
  disabled: boolean;
  targetsLabel: string;
  noTargetsLabel: string;
  targets: { name: string; display_name: string }[];
  addLabel: string;
  canAdd: boolean;
  onChange: (choice: SocketChoice | null) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <select
      className={fieldClass}
      aria-label={i18nT("Choice for {value0}", { value0: socketTitle })}
      data-testid={testId}
      value={value}
      disabled={disabled}
      onChange={(event) => onChange(choiceFromValue(event.target.value))}
    >
      <option value="" disabled>
        {i18nT("Choose…")}
      </option>
      <optgroup label={targetsLabel}>
        {targets.length === 0 ? (
          <option value="none" disabled>
            {noTargetsLabel}
          </option>
        ) : (
          targets.map((type) => (
            <option key={type.name} value={`bind:${type.name}`}>
              {type.display_name}
            </option>
          ))
        )}
      </optgroup>
      <option value="add" disabled={!canAdd}>
        {addLabel}
      </option>
      <option value="skip">{i18nT("Leave empty")}</option>
    </select>
  );
}

/** Step two: one answer per template record type and link type. */
export function SocketBindingForm({
  template,
  ontology,
  choices,
  onChange,
  disabled,
  endTitles = {},
}: {
  template: SocketTemplate;
  ontology: TargetOntology;
  choices: BindingChoices;
  onChange: (next: BindingChoices) => void;
  disabled: boolean;
  /** Titles of link ends outside ``template``: on update, the record types
   *  an earlier version already bound. */
  endTitles?: Record<string, string>;
}) {
  const { t: i18nT } = useI18n();
  const socketTitle = new Map([
    ...Object.entries(endTitles),
    ...template.entity_types.map(
      (socket) => [socket.name, socket.display_name] as const,
    ),
  ]);
  const titleOf = (name: string) =>
    name === ANY_RECORD_TYPE
      ? i18nT("any record type")
      : (socketTitle.get(name) ?? name);

  return (
    <div className="flex max-h-[60vh] flex-col gap-4 overflow-y-auto">
      {template.entity_types.length > 0 ? (
      <section className="flex flex-col gap-1.5">
        <GroupLabel className="px-0">{i18nT("Record types")}</GroupLabel>
        <ul className="divide-y divide-border rounded-lg border border-border">
          {template.entity_types.map((socket) => {
            const targets = compatibleEntityTargets(socket, ontology);
            const canAdd = canAddEntitySocket(socket, ontology);
            return (
              <SocketRow
                key={socket.name}
                title={socket.display_name}
                summary={<EntitySummary socket={socket} />}
                select={
                  <SocketSelect
                    socketTitle={socket.display_name}
                    testId={`socket-entity-${socket.name}`}
                    value={choiceValue(choices.entityTypes[socket.name])}
                    disabled={disabled}
                    targetsLabel={i18nT("Use a record type you have")}
                    noTargetsLabel={i18nT("No matching record types")}
                    targets={targets}
                    addLabel={
                      canAdd
                        ? i18nT("Add to my project")
                        : i18nT("Add to my project (name already used)")
                    }
                    canAdd={canAdd}
                    onChange={(choice) =>
                      onChange(
                        chooseEntity(
                          template,
                          choices,
                          socket.name,
                          choice,
                          ontology,
                        ),
                      )
                    }
                  />
                }
              />
            );
          })}
        </ul>
      </section>
      ) : null}
      {template.relationship_types.length > 0 ? (
        <section className="flex flex-col gap-1.5">
          <GroupLabel className="px-0">{i18nT("Link types")}</GroupLabel>
          <ul className="divide-y divide-border rounded-lg border border-border">
            {template.relationship_types.map((socket) => (
              <LinkRow
                key={socket.name}
                socket={socket}
                ontology={ontology}
                choices={choices}
                onChange={onChange}
                disabled={disabled}
                titleOf={titleOf}
              />
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

function LinkRow({
  socket,
  ontology,
  choices,
  onChange,
  disabled,
  titleOf,
}: {
  socket: TemplateRelationshipSocket;
  ontology: TargetOntology;
  choices: BindingChoices;
  onChange: (next: BindingChoices) => void;
  disabled: boolean;
  titleOf: (name: string) => string;
}) {
  const { t: i18nT } = useI18n();
  const ends = linkEndState(socket, choices);
  const targets = compatibleRelationshipTargets(socket, choices, ontology);
  const canAdd = canAddRelationshipSocket(socket, choices, ontology);
  const hint =
    ends.kind === "end-skipped"
      ? i18nT("Left empty because {value0} is left empty", {
          value0: titleOf(ends.socket),
        })
      : ends.kind === "end-unanswered"
        ? i18nT("Answer {value0} first", { value0: titleOf(ends.socket) })
        : null;
  return (
    <SocketRow
      title={socket.display_name}
      summary={i18nT("Links {value0} to {value1}", {
        value0: titleOf(socket.from_entity_type),
        value1: titleOf(socket.to_entity_type),
      })}
      hint={hint}
      select={
        <SocketSelect
          socketTitle={socket.display_name}
          testId={`socket-link-${socket.name}`}
          value={choiceValue(choices.relationshipTypes[socket.name])}
          disabled={disabled || ends.kind !== "ready"}
          targetsLabel={i18nT("Use a link type you have")}
          noTargetsLabel={i18nT("No matching link types")}
          targets={targets}
          addLabel={
            canAdd || ends.kind !== "ready"
              ? i18nT("Add to my project")
              : i18nT("Add to my project (name already used)")
          }
          canAdd={canAdd}
          onChange={(choice) =>
            onChange(chooseRelationship(choices, socket.name, choice))
          }
        />
      }
    />
  );
}
