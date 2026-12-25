import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { FilterSpecBuilder } from "@/modules/transforms/FilterSpecBuilder";
import {
  createTransformFromFilterSpec,
  type FilterSpec,
} from "@/modules/transforms/filterSpec";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { CreateDestinationField } from "@/modules/library/CreateDestinationField";
import { useCreateDestination } from "@/modules/library/createDestination";

export function TransformFromFilterPage() {
  const { t: i18nT } = useI18n();
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const destination = useCreateDestination(projectId);

  const handleSubmit = async (
    displayName: string,
    spec: FilterSpec,
    description: string | null,
  ) => {
    const folder = destination.folder;
    if (!projectId || !folder) return;
    setSubmitting(true);
    setError(null);
    try {
      await createTransformFromFilterSpec(projectId, {
        display_name: displayName,
        description: description ?? undefined,
        spec,
      }, undefined, folder.id);
      // Navigate to the project workspace where the new
      // transform is now visible. We don't have a transform-
      // detail page yet — landing on the workspace gives the
      // operator the broadest follow-up surface. The
      // workspace doesn't currently consume a "highlight just-
      // created" hint, so don't pass router state we'd just
      // throw away.
      navigate(`/projects/${projectId}/workspace`);
    } catch (err) {
      const e = err as { message?: string; status?: number };
      setError(
        e?.message ??
          defineSourceText("Failed to create transform; check the browser console for details."),
      );
    } finally {
      setSubmitting(false);
    }
  };

  if (!projectId) {
    return (
      <div className="p-6 text-destructive">
        {i18nT("No project id in the URL.")}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6 p-6">
      <header className="flex flex-col gap-1">
        <Link
          to={`/projects/${projectId}/transforms`}
          className="text-xs text-muted-foreground hover:underline"
          data-testid="back-to-transforms"
        >
          {i18nT("← All transforms")}
        </Link>
        <h1 className="text-2xl font-semibold">
          {i18nT("New filter transform")}
        </h1>
        <p className="text-sm text-muted-foreground">
          {i18nT(
            "Compose a filter / aggregate over an existing datatable. The form builder generates a SQL transform you can run, schedule, or version like any other.",
          )}
        </p>
      </header>

      {error && (
        <div
          className="rounded border border-destructive/40 bg-destructive/10 p-4 text-sm text-destructive"
          data-testid="filter-spec-error"
        >
          {error}
        </div>
      )}

      <div className="max-w-xl">
        <CreateDestinationField
          projectId={projectId}
          destination={destination}
          disabled={submitting}
        />
      </div>

      <FilterSpecBuilder
        projectId={projectId}
        onSubmit={handleSubmit}
        submitting={submitting || !destination.folder}
      />
    </div>
  );
}
