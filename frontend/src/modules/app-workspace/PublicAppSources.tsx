import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import type { PillTone } from "@/components/ui/pill-tones";
import { SearchField } from "@/components/ui/search-field";
import { ErrorNote } from "@/components/ui/section";
import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { useI18n } from "@/lib/i18n";
import {
  updatePublicAppSources,
  type PublicAppPublicationState,
  type PublicAppSource,
} from "./appPublication";

interface ReadableProject {
  id: string;
  name: string;
}

/** The projects the signed-in person can read, for picking source projects. */
function useReadableProjects(): {
  projects: ReadableProject[];
  loading: boolean;
  failed: boolean;
} {
  const [projects, setProjects] = useState<ReadableProject[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    apiFetch<ReadableProject[]>("/auth/me/projects", {
      signal: controller.signal,
    })
      .then((loaded) => {
        setProjects(loaded);
        setLoading(false);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setFailed(true);
        setLoading(false);
      });
    return () => controller.abort();
  }, []);
  return { projects, loading, failed };
}

const STATUS_TONE: Record<PublicAppSource["status"], PillTone> = {
  pending: "warn",
  approved: "good",
  revoked: "danger",
};

/**
 * Pick the other projects an app reads. Each is a request: the project's own
 * managers approve it, and until they do the app reads nothing from it.
 * `declared` carries where each already-saved request stands.
 */
export function SourceProjectChoices({
  appProjectId,
  selected,
  onChange,
  declared,
  disabled,
}: {
  appProjectId: string;
  selected: string[];
  onChange: (next: string[]) => void;
  declared: PublicAppSource[];
  disabled?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const { projects, loading, failed } = useReadableProjects();
  const [filter, setFilter] = useState("");
  const statusLabel: Record<PublicAppSource["status"], string> = {
    pending: i18nT("Waiting for approval"),
    approved: i18nT("Approved"),
    revoked: i18nT("Revoked by its owners"),
  };
  const known = new Set(projects.map((project) => project.id));
  const choices = [
    ...projects.filter((project) => project.id !== appProjectId),
    // A saved source the person can no longer read stays listed so it can be removed.
    ...selected
      .filter((id) => id !== appProjectId && !known.has(id))
      .map((id) => ({ id, name: i18nT("A project you cannot read") })),
  ];
  const needle = filter.trim().toLowerCase();
  const shown = needle
    ? choices.filter((project) => project.name.toLowerCase().includes(needle))
    : choices;
  const bySource = new Map(declared.map((source) => [source.project_id, source]));
  const toggle = (id: string, on: boolean) =>
    onChange(on ? [...selected, id] : selected.filter((value) => value !== id));

  return (
    <div className="space-y-3 text-sm">
      <p className="text-xs leading-relaxed text-muted-foreground">
        {i18nT(
          "The app can also read other projects you can read. Each one needs approval from the people who manage that project, and the app reads nothing from it until they approve. If you lose access to a project, the app stops reading it.",
        )}
      </p>
      {failed ? (
        <ErrorNote>{i18nT("Your projects could not be loaded.")}</ErrorNote>
      ) : loading ? (
        <SkeletonRows
          label={i18nT("Loading your projects...")}
          count={4}
          density="compact"
        />
      ) : choices.length === 0 ? (
        <div className="rounded-xl border border-border/60 bg-surface-sunken px-3.5 py-4 text-center text-xs text-muted-foreground">
          {i18nT("You have no other projects to add.")}
        </div>
      ) : (
        <div className="space-y-2">
          {choices.length > 6 ? (
            <div className="flex items-center gap-3">
              <SearchField
                label={i18nT("Filter projects")}
                placeholder={i18nT("Filter projects")}
                value={filter}
                onValueChange={setFilter}
                density="compact"
                className="flex-1"
              />
              <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
                {i18nT("{value0} selected", { value0: String(selected.length) })}
              </span>
            </div>
          ) : null}
          {shown.length === 0 ? (
            <div className="rounded-xl border border-border/60 bg-surface-sunken px-3.5 py-4 text-center text-xs text-muted-foreground">
              {i18nT("No matching projects.")}
            </div>
          ) : (
            <ul className="max-h-64 divide-y divide-border/50 overflow-y-auto rounded-xl border border-border/60 bg-background">
              {shown.map((project) => {
                const source = bySource.get(project.id);
                const checked = selected.includes(project.id);
                return (
                  <li key={project.id}>
                    <label className="flex cursor-pointer items-center gap-3 px-3.5 py-2 text-meta transition-colors hover:bg-surface-hover has-[:checked]:bg-primary/[0.05] has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-60">
                      <input
                        type="checkbox"
                        className="h-4 w-4 shrink-0 cursor-pointer accent-primary"
                        checked={checked}
                        disabled={disabled}
                        onChange={(event) =>
                          toggle(project.id, event.target.checked)
                        }
                      />
                      <span className="min-w-0 flex-1 truncate">
                        {project.name}
                      </span>
                      {source && checked ? (
                        <Pill tone={STATUS_TONE[source.status]}>
                          {statusLabel[source.status]}
                        </Pill>
                      ) : null}
                    </label>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

/** The source projects chosen in the publish walkthrough, as its review step lists them. */
export function SourceProjectsReview({ selected }: { selected: string[] }) {
  const { t: i18nT } = useI18n();
  const { projects } = useReadableProjects();
  if (selected.length === 0) return null;
  const names = new Map(projects.map((project) => [project.id, project.name]));
  return (
    <div className="space-y-1">
      <p>
        {i18nT("It also asks to read {value0}.", {
          value0: selected
            .map((id) => names.get(id) ?? i18nT("a project"))
            .join(", "),
        })}
      </p>
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "The app reads nothing from these until the people who manage each one approve.",
        )}
      </p>
    </div>
  );
}

/** The source projects of a published app: pick, save, and see where each approval stands. */
export function PublishedAppSources({
  workspaceId,
  appProjectId,
  declared,
  onSaved,
}: {
  workspaceId: string;
  appProjectId: string;
  declared: PublicAppSource[];
  onSaved: (state: PublicAppPublicationState) => void;
}) {
  const { t: i18nT } = useI18n();
  const saved = declared.map((source) => source.project_id);
  const [selected, setSelected] = useState(saved);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const changed =
    selected.length !== saved.length ||
    selected.some((id) => !saved.includes(id));

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const next = await updatePublicAppSources(workspaceId, selected);
      onSaved(next);
      setSelected(
        (next.publication?.sources ?? []).map((source) => source.project_id),
      );
    } catch (failure) {
      setError(
        extractErrorMessage(
          failure,
          i18nT("The source projects could not be saved."),
        ),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3">
      <SourceProjectChoices
        appProjectId={appProjectId}
        selected={selected}
        onChange={setSelected}
        declared={declared}
        disabled={busy}
      />
      {error ? <ErrorNote>{error}</ErrorNote> : null}
      {changed ? (
        <div className="flex items-center justify-between gap-3 rounded-xl border border-border/60 bg-surface-sunken px-3.5 py-2">
          <span className="text-xs text-muted-foreground">
            {i18nT("Unsaved source project changes")}
          </span>
          <Button
            type="button"
            size="xs"
            disabled={busy}
            onClick={() => void save()}
          >
            {i18nT("Save source projects")}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
