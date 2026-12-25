import { IconDeviceFloppy, IconLoader2, IconTrash } from "@tabler/icons-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { AssetInfoSection } from "@/modules/asset-info/AssetInfoLayout";
import type { AssetKind } from "@/modules/workspace/api";
import {
  deleteAssetNote,
  fetchAssetNote,
  upsertAssetNote,
  type AssetNoteRead,
} from "./api";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

const IS_APPLE =
  typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.userAgent);

interface AssetNoteEditorProps {
  projectId: string;
  assetKind: AssetKind;
  assetId: string;
  /** Called with the saved body (null once deleted), for views that list it. */
  onChange?: (body: string | null) => void;
  /** Render without the "Notes" section frame, inside a section of the host's. */
  bare?: boolean;
}

type LoadState =
  | { status: "loading" }
  | { status: "ready"; note: AssetNoteRead | null; draft: string }
  | { status: "error"; message: LocalizedText };

/** Per-asset markdown note attached to the bottom of each asset's info
 * page. Version-checked on save via ``if_match_version`` so a second
 * tab trying to overwrite a stale draft gets a 409 the user can
 * resolve deliberately rather than silently losing work. */
export function AssetNoteEditor({
  projectId,
  assetKind,
  assetId,
  onChange,
  bare = false,
}: AssetNoteEditorProps) {
  const { t: i18nT } = useI18n();
  const [state, setState] = useState<LoadState>({ status: "loading" });
  const [saving, setSaving] = useState(false);
  // Guards setState calls from mutation callbacks against unmounted
  // components. The load effect's ``cancelled`` flag only covers the
  // initial fetch, not save/remove responses that can resolve after
  // unmount.
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    setState({ status: "loading" });
    fetchAssetNote(projectId, assetKind, assetId)
      .then((note) => {
        if (cancelled) return;
        setState({
          status: "ready",
          note,
          draft: note?.body ?? "",
        });
      })
      .catch((err) => {
        if (cancelled) return;
        setState({
          status: "error",
          message:
            err instanceof Error
              ? err.message
              : defineText("Failed to load note"),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, assetKind, assetId]);

  const save = useCallback(async () => {
    if (state.status !== "ready" || saving) return;
    setSaving(true);
    try {
      const saved = await upsertAssetNote(
        projectId,
        assetKind,
        assetId,
        state.draft,
        state.note?.version,
      );
      if (!mounted.current) return;
      setState({ status: "ready", note: saved, draft: saved.body });
      toast.success(i18nT("Note saved"));
      onChange?.(saved.body);
    } catch (err) {
      if (mounted.current) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Failed to save note"),
        );
      }
    } finally {
      if (mounted.current) setSaving(false);
    }
  }, [state, saving, projectId, assetKind, assetId, i18nT, onChange]);

  const remove = useCallback(async () => {
    if (state.status !== "ready" || state.note === null || saving) return;
    setSaving(true);
    try {
      await deleteAssetNote(projectId, assetKind, assetId);
      if (!mounted.current) return;
      setState({ status: "ready", note: null, draft: "" });
      toast.success(i18nT("Note removed"));
      onChange?.(null);
    } catch (err) {
      if (mounted.current) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Failed to remove note"),
        );
      }
    } finally {
      if (mounted.current) setSaving(false);
    }
  }, [state, saving, projectId, assetKind, assetId, i18nT, onChange]);

  // The box grows with the note (up to a cap, then scrolls) so a long note
  // reads as a note, not a two-line peephole.
  const textarea = useRef<HTMLTextAreaElement | null>(null);
  const draft = state.status === "ready" ? state.draft : "";
  useLayoutEffect(() => {
    const box = textarea.current;
    if (!box) return;
    box.style.height = "auto";
    box.style.height = `${Math.min(box.scrollHeight + 2, 384)}px`;
  }, [draft]);

  const frame = (children: ReactNode, action?: ReactNode) =>
    bare ? (
      <div className="space-y-1.5" data-testid="asset-note-editor">
        {action ? (
          <div className="flex justify-end text-caption text-muted-foreground">
            {action}
          </div>
        ) : null}
        {children}
      </div>
    ) : (
      <AssetInfoSection
        title={i18nT("Notes")}
        data-testid="asset-note-editor"
        action={action}
      >
        {children}
      </AssetInfoSection>
    );

  if (state.status === "loading") {
    return frame(
      <div className="text-muted-foreground flex items-center gap-2 text-sm">
        <IconLoader2 className="h-4 w-4 animate-spin" />
        {i18nT("Loading note…")}
      </div>,
    );
  }

  if (state.status === "error") {
    return frame(
      <div className="text-sm text-destructive">{i18nT(state.message)}</div>,
    );
  }

  const dirty = state.draft !== (state.note?.body ?? "");
  const existing = state.note !== null;

  return frame(
    <div className="space-y-2">
      <textarea
        ref={textarea}
        rows={4}
        value={state.draft}
        onChange={(e) => setState({ ...state, draft: e.target.value })}
        onKeyDown={(e) => {
          // Ctrl/Cmd-Enter commits without leaving the textarea.
          if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
            e.preventDefault();
            void save();
          }
        }}
        disabled={saving}
        placeholder={i18nT(
          "What is this, where does it come from, and what uses it?",
        )}
        aria-label={i18nT("Note")}
        data-testid="asset-note-textarea"
        className="min-h-24 w-full resize-y rounded-md border border-input bg-transparent px-3 py-2 text-sm leading-relaxed outline-none transition-[color,box-shadow] placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
      />
      <div className="flex items-center gap-2">
        <Button
          type="button"
          size="xs"
          onClick={() => void save()}
          disabled={!dirty || saving}
          data-testid="asset-note-save"
        >
          <IconDeviceFloppy className="h-3.5 w-3.5" />
          {i18nT("Save")}
        </Button>
        {dirty ? (
          <span className="text-caption text-muted-foreground">
            {i18nT("Unsaved · {value0} to save", {
              value0: IS_APPLE ? "⌘↵" : i18nT("Ctrl+Enter"),
            })}
          </span>
        ) : null}
        {existing && (
          <Button
            type="button"
            variant="ghost"
            size="xs"
            onClick={() => void remove()}
            disabled={saving}
            className="text-muted-foreground hover:text-destructive ml-auto"
            data-testid="asset-note-delete"
            title={i18nT("Delete note")}
            aria-label={i18nT("Delete note")}
          >
            <IconTrash className="h-3.5 w-3.5" />
            <span className="sr-only">{i18nT("Delete note")}</span>
          </Button>
        )}
      </div>
    </div>,
    existing && state.note ? (
      <span className="text-caption text-muted-foreground">
        {i18nT("v {value0} · updated {value1} {value2}", {
          value0: state.note.version,
          value1: " ",
          value2: new Date(state.note.updated_at).toLocaleString(
            getActiveLocale(),
          ),
        })}
      </span>
    ) : null,
  );
}
