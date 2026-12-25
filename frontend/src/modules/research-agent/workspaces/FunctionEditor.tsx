import { python } from "@codemirror/lang-python";
import { EditorView } from "@codemirror/view";
import {
  IconArrowLeft,
  IconDeviceFloppy,
  IconLoader2,
} from "@tabler/icons-react";
import CodeMirror from "@uiw/react-codemirror";
import { useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { useTheme } from "@/providers/ThemeProvider";
import type {
  ManagedPipelineNodeRead,
  FunctionRead,
} from "@/modules/pipelines/api";
import { useI18n } from "@/lib/i18n";

export function FunctionEditor({
  node,
  functionAsset,
  source,
  onSourceChange,
  onSaveSource,
  onBackToCanvas,
}: {
  node: ManagedPipelineNodeRead;
  functionAsset: FunctionRead;
  source: string;
  onSourceChange: (sourceCode: string) => void;
  onSaveSource: (
    functionId: string,
    sourceCode: string,
  ) => Promise<FunctionRead | null>;
  onBackToCanvas: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { resolved: colorScheme } = useTheme();
  const [saving, setSaving] = useState(false);

  const editorExtensions = useMemo(
    () => [python(), EditorView.lineWrapping],
    [],
  );
  const dirty = source !== functionAsset.source_code;

  async function save() {
    setSaving(true);
    try {
      const updated = await onSaveSource(functionAsset.id, source);
      if (updated) {
        onSourceChange(updated.source_code);
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex h-full min-h-[560px] flex-col overflow-hidden rounded-md border border-border bg-background">
      <div className="flex min-h-11 items-center gap-2 border-b border-border px-3">
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="h-8 w-8 p-0"
          onClick={onBackToCanvas}
          aria-label={i18nT("Back to canvas")}
        >
          <IconArrowLeft className="h-4 w-4" />
        </Button>
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-semibold text-foreground">
            {functionAsset.name}
          </div>
          <div className="truncate text-caption text-muted-foreground">
            {node.display_name || node.node_key}
            {dirty ? i18nT("· unsaved edits") : ""}
          </div>
        </div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="h-8"
          onClick={() => void save()}
          disabled={saving || !dirty}
        >
          {saving ? (
            <IconLoader2 className="h-4 w-4 animate-spin" />
          ) : (
            <IconDeviceFloppy className="h-4 w-4" />
          )}{" "}
          {i18nRich("Save")}
        </Button>
      </div>
      <CodeMirror
        value={source}
        height="100%"
        basicSetup
        theme={colorScheme}
        extensions={editorExtensions}
        onChange={onSourceChange}
        data-testid="function-source-editor"
        className="min-h-0 flex-1 overflow-hidden text-sm [&_.cm-editor]:h-full [&_.cm-focused]:outline-none [&_.cm-scroller]:font-mono"
      />
    </div>
  );
}
