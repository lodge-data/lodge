/**
 * The installer's answer for every template record type and link type, and
 * the rules install enforces (docs/architecture/app-templates.md, Sockets and bindings):
 * a record type binds only to a type of the same kind (operational or world);
 * a link type binds only to a type whose ends equal the resolved ends; Add is
 * refused when the project already has a type of that name; a link whose end
 * is left empty can only be left empty.
 */

import { defineSourceText } from "@/lib/i18n";
import type {
  EntityTypeDetail,
  RelationshipTypeDetail,
} from "@/modules/ontology-studio/schemaApi";

import type {
  AppTemplate,
  AppTemplateInstallRequest,
  SocketBinding,
  TemplateEntitySocket,
  TemplateRelationshipSocket,
} from "./api";

/** The sockets the form answers: a whole template on install, or the
 *  sockets new in a version on update. */
export type SocketTemplate = Pick<
  AppTemplate,
  "entity_types" | "relationship_types"
>;

/** The fields of the project's record types the form reads. */
type TargetEntityType = Pick<
  EntityTypeDetail,
  "name" | "display_name" | "stratum" | "deprecated_at"
>;

/** The fields of the project's link types the form reads. */
type TargetRelationshipType = Pick<
  RelationshipTypeDetail,
  | "name"
  | "display_name"
  | "from_entity_type"
  | "to_entity_type"
  | "deprecated_at"
>;

export interface TargetOntology {
  entityTypes: TargetEntityType[];
  relationshipTypes: TargetRelationshipType[];
}

export type SocketChoice =
  { kind: "bind"; target: string } | { kind: "add" } | { kind: "skip" };

/** ``null`` is a socket the installer has not answered yet. */
export interface BindingChoices {
  entityTypes: Record<string, SocketChoice | null>;
  relationshipTypes: Record<string, SocketChoice | null>;
}

/** Live types of the same stratum, the only valid bind targets. */
export function compatibleEntityTargets(
  socket: TemplateEntitySocket,
  ontology: TargetOntology,
): TargetEntityType[] {
  return ontology.entityTypes.filter(
    (type) => type.deprecated_at === null && type.stratum === socket.stratum,
  );
}

/** Add is refused when the project already has a record type of that name. */
export function canAddEntitySocket(
  socket: TemplateEntitySocket,
  ontology: TargetOntology,
): boolean {
  return !ontology.entityTypes.some((type) => type.name === socket.name);
}

/** The project type name a record-type socket resolves to, or ``null``
 *  when it is unanswered or left empty. */
export function resolvedEntityName(
  socketName: string,
  choices: BindingChoices,
): string | null {
  const choice = choices.entityTypes[socketName];
  if (!choice || choice.kind === "skip") return null;
  return choice.kind === "bind" ? choice.target : socketName;
}

/** A link end that accepts any record type. */
export const ANY_RECORD_TYPE = "*";

type LinkEndState =
  /** Both ends resolve to a project type. */
  | { kind: "ready"; from: string; to: string }
  /** An end is left empty, so the link can only be left empty. */
  | { kind: "end-skipped"; socket: string }
  /** An end is not answered yet. */
  | { kind: "end-unanswered"; socket: string };

export function linkEndState(
  socket: TemplateRelationshipSocket,
  choices: BindingChoices,
): LinkEndState {
  const resolved: string[] = [];
  for (const end of [socket.from_entity_type, socket.to_entity_type]) {
    // An end that is not one of the template's record types (the "any
    // record type" wildcard) resolves to itself, as install resolves it.
    if (!(end in choices.entityTypes)) {
      resolved.push(end);
      continue;
    }
    const choice = choices.entityTypes[end];
    if (choice === null) return { kind: "end-unanswered", socket: end };
    if (choice.kind === "skip") return { kind: "end-skipped", socket: end };
    resolved.push(resolvedEntityName(end, choices)!);
  }
  return { kind: "ready", from: resolved[0], to: resolved[1] };
}

/** A project link end accepts the resolved end when it is the same type or
 *  the "any record type" wildcard. */
function endAccepts(targetEnd: string, resolvedEnd: string): boolean {
  return targetEnd === ANY_RECORD_TYPE || targetEnd === resolvedEnd;
}

/** Live link types whose ends accept the resolved ends. */
export function compatibleRelationshipTargets(
  socket: TemplateRelationshipSocket,
  choices: BindingChoices,
  ontology: TargetOntology,
): TargetRelationshipType[] {
  const ends = linkEndState(socket, choices);
  if (ends.kind !== "ready") return [];
  return ontology.relationshipTypes.filter(
    (type) =>
      type.deprecated_at === null &&
      endAccepts(type.from_entity_type, ends.from) &&
      endAccepts(type.to_entity_type, ends.to),
  );
}

export function canAddRelationshipSocket(
  socket: TemplateRelationshipSocket,
  choices: BindingChoices,
  ontology: TargetOntology,
): boolean {
  return (
    linkEndState(socket, choices).kind === "ready" &&
    !ontology.relationshipTypes.some((type) => type.name === socket.name)
  );
}

function entityChoiceValid(
  socket: TemplateEntitySocket,
  choice: SocketChoice,
  ontology: TargetOntology,
): boolean {
  if (choice.kind === "skip") return true;
  if (choice.kind === "add") return canAddEntitySocket(socket, ontology);
  return compatibleEntityTargets(socket, ontology).some(
    (type) => type.name === choice.target,
  );
}

function relationshipChoiceValid(
  socket: TemplateRelationshipSocket,
  choice: SocketChoice,
  choices: BindingChoices,
  ontology: TargetOntology,
): boolean {
  if (choice.kind === "skip") return true;
  if (choice.kind === "add") {
    return canAddRelationshipSocket(socket, choices, ontology);
  }
  return compatibleRelationshipTargets(socket, choices, ontology).some(
    (type) => type.name === choice.target,
  );
}

/**
 * Brings every link answer in line with the record-type answers: a link with
 * an end left empty is left empty too, and an answer the new ends no longer
 * allow goes back to unanswered so the installer decides it again.
 */
function reconcileRelationshipChoices(
  template: SocketTemplate,
  choices: BindingChoices,
  ontology: TargetOntology,
): BindingChoices {
  const relationshipTypes: BindingChoices["relationshipTypes"] = {};
  for (const socket of template.relationship_types) {
    const ends = linkEndState(socket, choices);
    const current = choices.relationshipTypes[socket.name] ?? null;
    if (ends.kind === "end-skipped") {
      relationshipTypes[socket.name] = { kind: "skip" };
    } else if (ends.kind === "end-unanswered") {
      relationshipTypes[socket.name] =
        current?.kind === "skip" ? current : null;
    } else {
      relationshipTypes[socket.name] =
        current && relationshipChoiceValid(socket, current, choices, ontology)
          ? current
          : null;
    }
  }
  return { ...choices, relationshipTypes };
}

/** One value per socket, keyed by socket name, in template order. */
function bySocket<S extends { name: string }, R>(
  sockets: readonly S[],
  value: (socket: S) => R,
): Record<string, R> {
  return Object.fromEntries(
    sockets.map((socket) => [socket.name, value(socket)]),
  );
}

/** The socket's suggestion as a bind answer when it is a valid choice. */
function suggestedChoice(
  suggestion: string | null,
  valid: (choice: SocketChoice) => boolean,
): SocketChoice | null {
  if (!suggestion) return null;
  const choice: SocketChoice = { kind: "bind", target: suggestion };
  return valid(choice) ? choice : null;
}

/** Prefills every socket whose suggestion is a valid choice in this project. */
export function initialChoices(
  template: SocketTemplate,
  ontology: TargetOntology,
  /** Record types outside ``template`` that its links name, already
   *  answered: on update, the ends an earlier version bound. */
  fixedEntities: Record<string, SocketChoice> = {},
): BindingChoices {
  const entityTypes = {
    ...fixedEntities,
    ...bySocket(template.entity_types, (socket) =>
      suggestedChoice(socket.suggestion, (choice) =>
        entityChoiceValid(socket, choice, ontology),
      ),
    ),
  };
  const withEntities: BindingChoices = { entityTypes, relationshipTypes: {} };
  const relationshipTypes = bySocket(template.relationship_types, (socket) =>
    suggestedChoice(socket.suggestion, (choice) =>
      relationshipChoiceValid(socket, choice, withEntities, ontology),
    ),
  );
  return reconcileRelationshipChoices(
    template,
    { entityTypes, relationshipTypes },
    ontology,
  );
}

/** Sets one record-type answer and re-checks every link answer against it. */
export function chooseEntity(
  template: SocketTemplate,
  choices: BindingChoices,
  socketName: string,
  choice: SocketChoice | null,
  ontology: TargetOntology,
): BindingChoices {
  return reconcileRelationshipChoices(
    template,
    {
      ...choices,
      entityTypes: { ...choices.entityTypes, [socketName]: choice },
    },
    ontology,
  );
}

export function chooseRelationship(
  choices: BindingChoices,
  socketName: string,
  choice: SocketChoice | null,
): BindingChoices {
  return {
    ...choices,
    relationshipTypes: { ...choices.relationshipTypes, [socketName]: choice },
  };
}

/** Names of sockets still unanswered or answered with a choice install
 *  would refuse. Empty means Install can run. */
export function unansweredSockets(
  template: SocketTemplate,
  choices: BindingChoices,
  ontology: TargetOntology,
): string[] {
  const entityOpen = bySocket(template.entity_types, (socket) => {
    const choice = choices.entityTypes[socket.name];
    return !choice || !entityChoiceValid(socket, choice, ontology);
  });
  const relationshipOpen = bySocket(template.relationship_types, (socket) => {
    const choice = choices.relationshipTypes[socket.name];
    return (
      !choice || !relationshipChoiceValid(socket, choice, choices, ontology)
    );
  });
  return [
    ...Object.keys(entityOpen).filter((name) => entityOpen[name]),
    ...Object.keys(relationshipOpen).filter((name) => relationshipOpen[name]),
  ];
}

function toBinding(choice: SocketChoice): SocketBinding {
  if (choice.kind === "bind") return { bind: choice.target };
  if (choice.kind === "add") return { add: true };
  return { skip: true };
}

/** The install request body. Throws when any socket is unanswered, so a
 *  partial answer never reaches the server. */
export function buildInstallRequest(
  template: SocketTemplate,
  choices: BindingChoices,
): AppTemplateInstallRequest {
  return {
    entity_types: bySocket(template.entity_types, (socket) => {
      const choice = choices.entityTypes[socket.name];
      if (!choice) {
        throw new Error(
          defineSourceText("Record type {value0} is unanswered", {
            value0: socket.name,
          }),
        );
      }
      return toBinding(choice);
    }),
    relationship_types: bySocket(template.relationship_types, (socket) => {
      const choice = choices.relationshipTypes[socket.name];
      if (!choice) {
        throw new Error(
          defineSourceText("Link type {value0} is unanswered", {
            value0: socket.name,
          }),
        );
      }
      return toBinding(choice);
    }),
  };
}

/** ``<select>`` value for a choice: ``bind:<name>``, ``add``, ``skip`` or
 *  the empty string for unanswered. */
export function choiceValue(choice: SocketChoice | null | undefined): string {
  if (!choice) return "";
  return choice.kind === "bind" ? `bind:${choice.target}` : choice.kind;
}

export function choiceFromValue(value: string): SocketChoice | null {
  if (value === "add") return { kind: "add" };
  if (value === "skip") return { kind: "skip" };
  if (value.startsWith("bind:")) {
    return { kind: "bind", target: value.slice("bind:".length) };
  }
  return null;
}
