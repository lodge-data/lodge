import { python } from "@codemirror/lang-python";
import { EditorView } from "@codemirror/view";
import CodeMirror from "@uiw/react-codemirror";
import { useMemo } from "react";
import { transformPeerCursorDecorations } from "../transformCursorAwareness";
import type { TransformRealtimePeer } from "../useTransformRealtimeSource";

export function TransformSourceCodeEditor({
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
  const editorExtensions = useMemo(() => {
    const peerDecorations = EditorView.decorations.compute(["doc"], (state) =>
      transformPeerCursorDecorations(peers, state.doc.length),
    );
    return transformKind === "python"
      ? [python(), EditorView.lineWrapping, peerDecorations]
      : [EditorView.lineWrapping, peerDecorations];
  }, [peers, transformKind]);

  return (
    <CodeMirror
      id="source-code"
      value={source}
      height="100%"
      basicSetup
      theme={colorScheme}
      extensions={editorExtensions}
      editable={editorReady}
      onChange={setSource}
      onUpdate={(update) => {
        const selection = update.state.selection.main;
        publishCursor(selection.from, selection.to);
      }}
      data-testid="source-code-editor"
      className="border-input min-h-0 flex-1 overflow-hidden rounded-md border text-sm [&_.cm-editor]:h-full [&_.cm-focused]:outline-none [&_.cm-scroller]:font-mono"
    />
  );
}
