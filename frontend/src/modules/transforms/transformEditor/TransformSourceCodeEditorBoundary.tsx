import { lazy, Suspense } from "react";
import type { TransformRealtimePeer } from "../useTransformRealtimeSource";
import { useI18n } from "@/lib/i18n";

const LazyTransformSourceCodeEditor = lazy(() =>
  import("./TransformSourceCodeEditor").then((module) => ({
    default: module.TransformSourceCodeEditor,
  })),
);

export function TransformSourceCodeEditorBoundary({
  source,
  editorReady,
  colorScheme,
  transformKind,
  peers,
  setSource,
  publishCursor,
}: {
  source: string;
  editorReady: boolean;
  colorScheme: "light" | "dark";
  transformKind: string | null | undefined;
  peers: TransformRealtimePeer[];
  setSource: (value: string) => void;
  publishCursor: (anchor: number, head: number) => void;
}) {
  return (
    <Suspense fallback={<SourceEditorSkeleton />}>
      <LazyTransformSourceCodeEditor
        source={source}
        editorReady={editorReady}
        colorScheme={colorScheme}
        transformKind={transformKind}
        peers={peers}
        setSource={setSource}
        publishCursor={publishCursor}
      />
    </Suspense>
  );
}

function SourceEditorSkeleton() {
  const { t: i18nT } = useI18n();
  return (
    <div
      aria-busy="true"
      aria-label={i18nT("Loading source editor")}
      className="border-input min-h-0 flex-1 overflow-hidden rounded-md border bg-card"
    >
      <div className="border-b bg-muted/30 px-3 py-2">
        <div className="h-3 w-32 animate-pulse rounded bg-muted" />
      </div>
      <div className="space-y-3 p-4">
        <div className="h-3 w-11/12 animate-pulse rounded bg-muted/70" />
        <div className="h-3 w-8/12 animate-pulse rounded bg-muted/70" />
        <div className="h-3 w-10/12 animate-pulse rounded bg-muted/70" />
        <div className="h-3 w-6/12 animate-pulse rounded bg-muted/70" />
      </div>
    </div>
  );
}
