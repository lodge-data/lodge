import type { TransformSummary } from "../api";
import type { TransformRealtimePeer } from "../useTransformRealtimeSource";
import { TransformSourceCodeEditorBoundary } from "./TransformSourceCodeEditorBoundary";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

export function TransformSourcePanel({
  transform,
  source,
  editorReady,
  colorScheme,
  peers,
  setSource,
  publishCursor,
}: {
  transform: TransformSummary;
  source: string;
  editorReady: boolean;
  colorScheme: "light" | "dark";
  peers: TransformRealtimePeer[];
  setSource: (value: string) => void;
  publishCursor: (anchor: number, head: number) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <section className="flex min-h-0 flex-col gap-2">
      <div className="flex items-center justify-between gap-3">
        <label className="text-sm font-medium" htmlFor="source-code">
          {i18nT("Source code")}
        </label>
        <span className="text-muted-foreground text-xs">
          {i18nRich("{value0} characters", {
            value0: source.length.toLocaleString(getActiveLocale()),
          })}
        </span>
      </div>
      <TransformSourceCodeEditorBoundary
        source={source}
        editorReady={editorReady}
        colorScheme={colorScheme}
        transformKind={transform.kind}
        peers={peers}
        setSource={setSource}
        publishCursor={publishCursor}
      />
    </section>
  );
}
