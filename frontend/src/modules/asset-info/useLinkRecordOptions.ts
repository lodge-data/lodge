import { useEffect, useMemo, useState } from "react";

import { extractErrorMessage } from "@/api/response";
import { useOrganizationProjects } from "@/hooks/useOrganizationProjects";
import { defineSourceText } from "@/lib/i18n";
import {
  listEntityTypes,
  listRelationshipTypesDetailed,
} from "@/modules/ontology-studio/schemaApi";
import { useProjectEntityTypes } from "@/modules/ontology-studio/useProjectEntityTypes";
import {
  kindAndDescendants,
  linkKindChoices,
  type LinkKindChoice,
} from "./linkRecordModel";

interface LoadedOptions {
  key: string;
  choices: LinkKindChoice[];
  error: string | null;
}

/**
 * The link kinds this record can take part in, the projects whose records
 * the other side can name, and the kinds a search of each side accepts.
 */
export function useLinkRecordOptions(
  projectId: string,
  recordType: string,
  enabled: boolean,
) {
  const organization = useOrganizationProjects(
    projectId,
    "ontology.data.read",
    enabled,
  );
  const key = `${projectId}:${recordType}`;
  const [loaded, setLoaded] = useState<LoadedOptions | null>(null);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    Promise.all([
      listRelationshipTypesDetailed(projectId, controller.signal),
      listEntityTypes(projectId, controller.signal),
    ])
      .then(([linkTypes, kinds]) => {
        if (controller.signal.aborted) return;
        setLoaded({
          key,
          choices: linkKindChoices(linkTypes, recordType, kinds, projectId),
          error: null,
        });
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        setLoaded({
          key,
          choices: [],
          error: extractErrorMessage(
            cause,
            defineSourceText("Failed to load link kinds"),
          ),
        });
      });
    return () => controller.abort();
  }, [enabled, key, projectId, recordType]);

  const current = loaded?.key === key ? loaded : null;
  return useMemo(() => {
    const readable = new Set([
      projectId,
      ...organization.projects.map((project) => project.id),
    ]);
    return {
      choices: current?.choices ?? [],
      /** Whether the caller may read the records of a choice's other side. */
      canReadOther: (choice: LinkKindChoice) =>
        readable.has(choice.otherProjectId),
      projectName: (id: string) =>
        id === projectId
          ? defineSourceText("this project")
          : (organization.names.get(id) ?? defineSourceText("another project")),
      loading: enabled && (current === null || organization.loading),
      error: current?.error ?? organization.error,
    };
  }, [current, enabled, organization, projectId]);
}

/** The kinds a search of the other side accepts, read from that project. */
export function useOtherSideKinds(choice: LinkKindChoice | null) {
  const kind = choice?.otherEntityType ?? "*";
  const projectId = kind === "*" ? null : (choice?.otherProjectId ?? null);
  // On a failed read the search still finds records of the declared kind itself.
  const types = useProjectEntityTypes(projectId);
  return {
    kinds: projectId ? kindAndDescendants(kind, types.rows) : [],
    loading: types.loading,
    error: types.error,
  };
}
