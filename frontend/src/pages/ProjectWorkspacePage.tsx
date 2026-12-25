import { lazy, Suspense } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { useActiveProject } from "@/hooks/useActiveProject";
import { LibraryBrowser } from "@/modules/library/LibraryBrowser";

const Catalog = lazy(() =>
  import("@/modules/library/ProjectAssetCatalog").then((module) => ({
    default: module.ProjectAssetCatalog,
  })),
);

export function ProjectWorkspacePage() {
  const { projectId } = useParams<{ projectId: string }>();
  const { activeProjectId } = useActiveProject();
  const [params] = useSearchParams();
  const id = projectId ?? activeProjectId;
  if (!id) return null;
  if (params.get("library_view") === "all")
    return (
      <Suspense fallback={null}>
        <Catalog />
      </Suspense>
    );
  return <LibraryBrowser key={id} projectId={id} />;
}
