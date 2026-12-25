import { useI18n } from "@/lib/i18n";
import type { TabularOntologyMapping } from "./api";
import {
  declaredLinkType,
  type RelationshipTargetContext,
} from "./foreignRelationshipTargets";
import {
  declaredTargetKind,
  identifierKindOptions,
  identifierProjectOptions,
  soleLinkTypeForKind,
  useIdentifierTargetNamespaces,
} from "./identifierTargets";
import type { RelationshipMappingDraft } from "./mappingDraftRelationships";
import { SourceRecordFields } from "./SourceRecordFields";

const SELECT_CLASS = "h-8 rounded border border-border bg-background px-2";

/**
 * The target of a row matched by identifier: the project that owns the
 * records, their kind, and the namespace whose claim holds the source value.
 * Only namespaces a save accepts for that kind in that project are offered.
 */
export function IdentifierTargetFields({
  entry,
  context,
  localCandidates,
  disabled,
  onChange,
}: {
  entry: RelationshipMappingDraft;
  context: RelationshipTargetContext;
  localCandidates: TabularOntologyMapping[];
  disabled: boolean;
  onChange: (patch: Partial<RelationshipMappingDraft>) => void;
}) {
  const { t: i18nT } = useI18n();
  const projectId = entry.target_project_id ?? null;
  const projects = identifierProjectOptions(entry.relationship_type, context);
  const kinds = identifierKindOptions(
    entry.relationship_type,
    projectId,
    context,
    localCandidates,
  );
  const namespaces = useIdentifierTargetNamespaces(
    projectId ?? context.projectId,
    entry.target_entity_type,
  );
  const declared = declaredLinkType(entry.relationship_type, context.linkTypes);
  const fixedKind = declaredTargetKind(declared);
  const namespaceListed = namespaces.namespaces.some(
    (namespace) => namespace.name === entry.target_identifier_namespace,
  );
  const projectName = (id: string | null) =>
    id === null
      ? i18nT("This project")
      : (context.projects.find((project) => project.id === id)?.name ??
        i18nT("another project"));

  function chooseProject(raw: string) {
    onChange({
      target_project_id: raw || null,
      target_entity_type: fixedKind,
      target_identifier_namespace: "",
    });
  }

  function chooseKind(kind: string) {
    const linkType = kind
      ? soleLinkTypeForKind(projectId, kind, context.linkTypes)
      : null;
    onChange({
      target_entity_type: kind || null,
      target_identifier_namespace: "",
      ...(linkType && !declared ? { relationship_type: linkType } : {}),
    });
  }

  return (
    <div className="space-y-2">
      <div className="grid gap-2 md:grid-cols-3">
        <select
          value={projectId ?? ""}
          onChange={(event) => chooseProject(event.target.value)}
          disabled={disabled || projects.length < 2}
          aria-label={i18nT("Project that holds the records")}
          className={SELECT_CLASS}
        >
          {projects.map((id) => (
            <option key={id ?? ""} value={id ?? ""}>
              {projectName(id)}
            </option>
          ))}
        </select>
        <select
          value={entry.target_entity_type ?? ""}
          onChange={(event) => chooseKind(event.target.value)}
          disabled={
            disabled || (fixedKind !== null && entry.target_entity_type === fixedKind)
          }
          aria-label={i18nT("Kind of record")}
          className={`${SELECT_CLASS} font-mono`}
        >
          <option value="">{i18nT("Kind of record")}</option>
          {kinds.map((kind) => (
            <option key={kind} value={kind}>
              {kind}
            </option>
          ))}
        </select>
        <select
          value={entry.target_identifier_namespace ?? ""}
          onChange={(event) =>
            onChange({ target_identifier_namespace: event.target.value })
          }
          disabled={
            disabled || !entry.target_entity_type || namespaces.loading
          }
          aria-label={i18nT("Identifier type")}
          className={`${SELECT_CLASS} font-mono`}
        >
          <option value="">{i18nT("Identifier type")}</option>
          {entry.target_identifier_namespace && !namespaceListed ? (
            <option value={entry.target_identifier_namespace}>
              {entry.target_identifier_namespace}
            </option>
          ) : null}
          {namespaces.namespaces.map((namespace) => (
            <option key={namespace.name} value={namespace.name}>
              {namespace.display_name === namespace.name
                ? namespace.name
                : `${namespace.display_name} (${namespace.name})`}
            </option>
          ))}
        </select>
      </div>
      {namespaces.error ? (
        <p className="text-caption text-destructive" role="alert">
          {namespaces.error}
        </p>
      ) : null}
      {entry.target_entity_type &&
      !namespaces.loading &&
      !namespaces.error &&
      namespaces.namespaces.length === 0 ? (
        <p className="text-caption text-muted-foreground">
          {i18nT(
            "No identifier type is declared unique for {kind} in {project}. Declare one as entity unique in the identifier claims of a mapping that creates {kind}, or in its resolution contract.",
            { kind: entry.target_entity_type, project: projectName(projectId) },
          )}
        </p>
      ) : null}
      {entry.target_identifier_namespace && !namespaces.loading && !namespaceListed ? (
        <p className="text-caption text-destructive" role="alert">
          {i18nT(
            "{namespace} is no longer declared unique for {kind} in {project}. Choose another identifier type.",
            {
              namespace: entry.target_identifier_namespace,
              kind: entry.target_entity_type ?? "",
              project: projectName(projectId),
            },
          )}
        </p>
      ) : null}
      <SourceRecordFields
        entry={entry}
        context={context}
        disabled={disabled}
        onChange={onChange}
      />
      <p className="text-caption text-muted-foreground">
        {i18nT(
          "Rows link only when exactly one record holds the value. No records are created.",
        )}
      </p>
    </div>
  );
}
