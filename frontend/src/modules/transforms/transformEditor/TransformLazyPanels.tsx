import { defineSourceText } from "@/lib/i18n";
import { lazy, Suspense, type ReactNode } from "react";
import type { TransformSummary } from "../api";

const LazyTransformTestsSection = lazy(() =>
  import("../TransformTestsSection").then((module) => ({
    default: module.TransformTestsSection,
  })),
);
const LazyTransformApprovalReleasePanel = lazy(() =>
  import("../TransformApprovalReleasePanel").then((module) => ({
    default: module.TransformApprovalReleasePanel,
  })),
);
const LazyTransformExecutionLineagePanel = lazy(() =>
  import("../TransformExecutionLineagePanel").then((module) => ({
    default: module.TransformExecutionLineagePanel,
  })),
);
const LazyTabularOntologyMappingPanel = lazy(() =>
  import("@/modules/tabular-ontology/TabularOntologyMappingPanel").then(
    (module) => ({ default: module.TabularOntologyMappingPanel }),
  ),
);

export function TransformTestsPanelBoundary({
  transformId,
}: {
  transformId: string;
}) {
  return (
    <PanelSuspense label={defineSourceText("Loading tests")}>
      <LazyTransformTestsSection transformId={transformId} />
    </PanelSuspense>
  );
}

export function TransformApprovalPanelBoundary({
  transform,
  versionReloadKey,
  onRestored,
  onTransformUpdated,
}: {
  transform: TransformSummary;
  versionReloadKey: number;
  onRestored: (restored: unknown) => void;
  onTransformUpdated: (transform: TransformSummary) => void;
}) {
  return (
    <PanelSuspense label={defineSourceText("Loading versions")}>
      <LazyTransformApprovalReleasePanel
        transform={transform}
        versionReloadKey={versionReloadKey}
        onRestored={onRestored}
        onTransformUpdated={onTransformUpdated}
      />
    </PanelSuspense>
  );
}

export function TransformLineagePanelBoundary({
  projectId,
  transformId,
  reloadKey,
}: {
  projectId: string;
  transformId: string;
  reloadKey: number;
}) {
  return (
    <PanelSuspense label={defineSourceText("Loading lineage")}>
      <LazyTransformExecutionLineagePanel
        projectId={projectId}
        transformId={transformId}
        reloadKey={reloadKey}
      />
    </PanelSuspense>
  );
}

export function TabularOntologyMappingPanelBoundary({
  projectId,
  datatableId,
  datatableName,
}: {
  projectId: string;
  datatableId: string;
  datatableName: string;
}) {
  return (
    <PanelSuspense label={defineSourceText("Loading mapping")}>
      <LazyTabularOntologyMappingPanel
        projectId={projectId}
        datatableId={datatableId}
        datatableName={datatableName}
        compact
      />
    </PanelSuspense>
  );
}

function PanelSuspense({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <Suspense fallback={<TransformPanelSkeleton label={label} />}>
      {children}
    </Suspense>
  );
}

function TransformPanelSkeleton({ label }: { label: string }) {
  return (
    <div
      aria-busy="true"
      aria-label={label}
      className="rounded-md border bg-card p-4 shadow-sm"
    >
      <div className="mb-4 flex items-center justify-between gap-4">
        <div className="h-4 w-36 animate-pulse rounded bg-muted" />
        <div className="h-7 w-20 animate-pulse rounded bg-muted" />
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        <div className="h-16 animate-pulse rounded bg-muted/70" />
        <div className="h-16 animate-pulse rounded bg-muted/70" />
        <div className="h-16 animate-pulse rounded bg-muted/70" />
      </div>
      <div className="mt-4 space-y-2">
        <div className="h-3 w-full animate-pulse rounded bg-muted/60" />
        <div className="h-3 w-5/6 animate-pulse rounded bg-muted/60" />
        <div className="h-3 w-2/3 animate-pulse rounded bg-muted/60" />
      </div>
    </div>
  );
}
