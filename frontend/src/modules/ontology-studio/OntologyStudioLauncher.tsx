import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { IconLoader2 } from "@tabler/icons-react";

import { apiFetch } from "@/api/client";
import { useAdminProjects } from "@/modules/admin/common/useAdminProjects";
import {
  isSectionTab,
  isStudioSection,
  SECTION_TABS,
  type OntologyWorkspaceRead,
  type StudioSection,
} from "./api";
import { defineSourceText, useI18n } from "@/lib/i18n";

// Maps a legacy admin ontology URL (shell + tab) onto the studio's
// section/tab pair so every pre-cutover deep link keeps landing on the
// equivalent surface.
export type LegacyOntologyShell = "vocabulary" | "curation" | "completeness";

// A section paired only with a tab that section actually declares. Typing the
// legacy maps against this makes a renamed/removed studio tab a compile error
// here, so the redirects can never drift silently.
type SectionTarget = {
  [S in StudioSection]: {
    section: S;
    tab?: (typeof SECTION_TABS)[S][number];
  };
}[StudioSection];

const VOCABULARY_TAB_MAP: Record<string, SectionTarget> = {
  "entity-types": { section: "schema", tab: "entity-types" },
  "relationship-types": { section: "schema", tab: "relationships" },
  properties: { section: "schema", tab: "properties" },
  snapshots: { section: "library", tab: "snapshots" },
  "import-export": { section: "library", tab: "import-export" },
  migrate: { section: "library", tab: "migrate" },
};

const COMPLETENESS_TAB_MAP: Record<string, SectionTarget> = {
  assets: { section: "extraction", tab: "sources" },
  runs: { section: "extraction", tab: "runs" },
  entities: { section: "extraction", tab: "entities" },
  config: { section: "extraction", tab: "sources" },
};

function resolveTarget(
  legacyShell: LegacyOntologyShell | undefined,
  params: URLSearchParams,
): { section: StudioSection; tab?: string } {
  const tab = params.get("tab") ?? "";
  if (legacyShell === "vocabulary") {
    if (params.get("rename_from"))
      return { section: "library", tab: "migrate" };
    return VOCABULARY_TAB_MAP[tab] ?? { section: "schema" };
  }
  if (legacyShell === "curation") {
    if (tab === "duplicates") {
      return { section: "resolution" };
    }
    return {
      section: "curation",
      tab: isSectionTab("curation", tab) ? tab : undefined,
    };
  }
  if (legacyShell === "completeness") {
    return (
      COMPLETENESS_TAB_MAP[tab] ??
      (params.get("run_id")
        ? { section: "extraction", tab: "runs" }
        : { section: "extraction" })
    );
  }
  const section = params.get("section");
  if (section === "setup") {
    return { section: "extraction", tab: "sources" };
  }
  if (section === "nameRules") {
    return { section: "resolution", tab: "name-rules" };
  }
  if (section === "rules") {
    return { section: "automations" };
  }
  if (section === "map") {
    if (params.get("action_type")) return { section: "actions" };
    if (params.get("entity_type"))
      return { section: "schema", tab: "entity-types" };
    return { section: "overview" };
  }
  return {
    section: isStudioSection(section) ? section : "overview",
    tab: tab || undefined,
  };
}

/**
 * Resolves (or creates) the project's Ontology Studio workspace and
 * forwards there. This is the compatibility front door for every legacy
 * /admin/ontology-* URL and for cross-surface deep links that know a
 * project but not a workspace id.
 */
export function OntologyStudioLauncher({
  legacyShell,
}: {
  legacyShell?: LegacyOntologyShell;
} = {}) {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [error, setError] = useState<string | null>(null);
  const launchedRef = useRef(false);
  const handleProjectLoadError = useCallback(
    (message: string) => setError(message),
    [],
  );
  const { projectId } = useAdminProjects({
    requestedProjectId: searchParams.get("project_id") ?? "",
    onError: handleProjectLoadError,
  });

  useEffect(() => {
    if (!projectId || launchedRef.current) return;
    launchedRef.current = true;
    let cancelled = false;
    void (async () => {
      try {
        const rows = await apiFetch<OntologyWorkspaceRead[]>(
          `/ontology-workspaces?project_id=${projectId}`,
        );
        let workspace = rows.at(0) ?? null;
        if (!workspace) {
          workspace = await apiFetch<OntologyWorkspaceRead>(
            "/ontology-workspaces",
            {
              method: "POST",
              body: JSON.stringify({
                project_id: projectId,
                name: defineSourceText("Data Map"),
              }),
            },
          );
        }
        if (cancelled) return;
        const target = resolveTarget(legacyShell, searchParams);
        const query = new URLSearchParams();
        query.set("section", target.section);
        if (target.tab) query.set("tab", target.tab);
        // rename_from is the legacy rename source; it maps onto entity_type
        // (unless an explicit entity_type is already present, forwarded below).
        const renameFrom = searchParams.get("rename_from");
        if (renameFrom && !searchParams.get("entity_type")) {
          query.set("entity_type", renameFrom);
        }
        // Forward every remaining original param wholesale so future studio
        // surfaces still receive things like ?operation=. section/tab are the
        // translated target; project_id scopes the launcher; rename_kind and
        // rename_from are legacy-only and consumed above. Forwarded params
        // are UNTRUSTED (anyone can craft the inbound link): any consumer in
        // the studio must validate them the way section/tab already are.
        const consumed = new Set([
          "project_id",
          "section",
          "tab",
          "rename_kind",
          "rename_from",
        ]);
        for (const [key, value] of searchParams.entries()) {
          if (consumed.has(key) || query.has(key)) continue;
          query.set(key, value);
        }
        navigate(
          `/projects/${projectId}/ontology-studio/${workspace.id}?${query.toString()}`,
          { replace: true },
        );
      } catch (err) {
        if (cancelled) return;
        launchedRef.current = false;
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Unable to open the Data Map"),
        );
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [legacyShell, navigate, projectId, searchParams]);

  return (
    <div className="flex h-full min-h-[50vh] flex-col items-center justify-center gap-2 text-sm text-muted-foreground">
      {error ? (
        <div className="rounded border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </div>
      ) : (
        <>
          <IconLoader2 className="h-5 w-5 animate-spin" />
          {i18nT("Opening the Data Map…")}
        </>
      )}
    </div>
  );
}
