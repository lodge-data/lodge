import {
  IconArrowRight,
  IconMinus,
  IconPencil,
  IconPlus,
} from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  type VersionDiffResponse,
  type VersionedAssetKind,
  diffVersions,
} from "@/modules/versions/api";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

interface Props {
  kind: VersionedAssetKind;
  assetId: string;
  /** Older version id (appears on the left side of the diff). */
  beforeId: string | null;
  /** Newer version id (appears on the right). */
  afterId: string | null;
  /** Called when the user closes the dialog. Parent resets
   * ``beforeId``/``afterId`` to ``null``. */
  onClose: () => void;
}

type State =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "ready"; diff: VersionDiffResponse }
  | { status: "error"; message: LocalizedText };

/** Dialog that shows the structured diff between two snapshots.
 *
 * Open is controlled by the parent (both ids non-null). Fetches
 * on mount + on id change; stale-response guard via the cancelled
 * flag so a rapid pick of a different pair can't land an older
 * diff behind a newer one. */
export function VersionDiffDialog({
  kind,
  assetId,
  beforeId,
  afterId,
  onClose,
}: Props) {
  const { t: i18nT } = useI18n();
  const [state, setState] = useState<State>({ status: "idle" });
  const open = beforeId !== null && afterId !== null;

  useEffect(() => {
    if (!open || !beforeId || !afterId) {
      queueMicrotask(() => setState({ status: "idle" }));
      return;
    }
    let cancelled = false;
    queueMicrotask(() => {
      if (!cancelled) setState({ status: "loading" });
    });
    diffVersions(kind, assetId, beforeId, afterId)
      .then((diff) => {
        if (!cancelled) setState({ status: "ready", diff });
      })
      .catch((err) => {
        if (!cancelled)
          setState({
            status: "error",
            message:
              err instanceof Error
                ? err.message
                : defineText("Failed to load diff"),
          });
      });
    return () => {
      cancelled = true;
    };
  }, [open, kind, assetId, beforeId, afterId]);

  return (
    <Dialog
      open={open}
      onOpenChange={(isOpen) => {
        if (!isOpen) onClose();
      }}
    >
      <DialogContent className="max-w-3xl" data-testid="version-diff-dialog">
        <DialogHeader>
          <DialogTitle>
            {state.status === "ready"
              ? i18nT("v{value0} → v{value1}", {
                  value0: state.diff.before.version_number,
                  value1: state.diff.after.version_number,
                })
              : i18nT("Compare versions")}
          </DialogTitle>
          <DialogDescription className="sr-only">
            {i18nT("Review the changes between these two version snapshots.")}
          </DialogDescription>
        </DialogHeader>
        {state.status === "loading" && (
          <p className="text-muted-foreground text-sm">
            {i18nT("Loading diff…")}
          </p>
        )}
        {state.status === "error" && (
          <p
            className="text-destructive text-sm"
            data-testid="version-diff-error"
          >
            {i18nT(state.message)}
          </p>
        )}
        {state.status === "ready" && (
          <DiffBody response={state.diff} kind={kind} />
        )}
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="outline">{i18nT("Close")}</Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// Transform diffs cover five distinct surfaces. The structured-diff
// payload returns flat path strings ("source_code", "schedule_cron",
// etc.) and a single "inputs" named-list-diff — readable but scrambled
// when a single bump touches source + tests + an input rename. Group
// the entries by section so the reader can scan each surface in
// isolation. Unknown paths fall through to the "Other" group rather
// than disappearing.
type TransformSectionLabel =
  | "Source"
  | "Inputs"
  | "Outputs"
  | "Config"
  | "Tests"
  | "Other";

const TRANSFORM_SECTION_PATHS: Record<TransformSectionLabel, string[]> = {
  Source: ["source_code"],
  Inputs: ["inputs"],
  Outputs: ["output", "output_asset_kind", "output_asset_id"],
  Config: [
    "kind",
    "schedule_cron",
    "auto_rerun_on_upstream",
    "display_name",
    "description",
  ],
  Tests: ["tests"],
  Other: [],
};

const TRANSFORM_SECTION_ORDER: TransformSectionLabel[] = [
  "Source",
  "Inputs",
  "Outputs",
  "Config",
  "Tests",
  "Other",
];

function transformSectionFor(path: string): TransformSectionLabel {
  for (const label of TRANSFORM_SECTION_ORDER) {
    const paths = TRANSFORM_SECTION_PATHS[label];
    for (const candidate of paths) {
      if (path === candidate || path.startsWith(`${candidate}.`)) {
        return label;
      }
    }
  }
  return "Other";
}

function DiffBody({
  response,
  kind,
}: {
  response: VersionDiffResponse;
  kind: VersionedAssetKind;
}) {
  const { t: i18nT } = useI18n();
  const { diff } = response;
  const hasChanges =
    diff.scalar_changes.length > 0 ||
    diff.named_list_diffs.length > 0 ||
    diff.opaque_list_changes.length > 0;

  if (!hasChanges) {
    return (
      <p
        className="text-muted-foreground text-sm"
        data-testid="version-diff-identical"
      >
        {i18nT(
          "{count, plural, one {No differences. # field unchanged.} other {No differences. # fields unchanged.}}",
          {
            count: diff.unchanged,
          },
        )}
      </p>
    );
  }

  if (kind === "transform") {
    return <TransformDiffBody diff={diff} />;
  }

  return (
    <div className="max-h-[60vh] space-y-3 overflow-auto">
      {diff.scalar_changes.length > 0 && (
        <section data-testid="version-diff-scalars">
          <h3 className="text-muted-foreground mb-1 text-caption font-semibold uppercase tracking-wide">
            {i18nT("Field changes")}
          </h3>
          <ul className="space-y-1">
            {diff.scalar_changes.map((c) => (
              <ScalarChangeRow key={c.path} change={c} />
            ))}
          </ul>
        </section>
      )}

      {diff.named_list_diffs.map((nld) => (
        <NamedListDiffSection
          key={nld.path}
          nld={nld}
          headingLabel={nld.path}
        />
      ))}

      {diff.opaque_list_changes.map((oc) => (
        <OpaqueListChangeRow key={oc.path} change={oc} />
      ))}

      <p className="text-muted-foreground text-caption italic">
        {i18nT(
          "{count, plural, one {# other field unchanged.} other {# other fields unchanged.}}",
          {
            count: diff.unchanged,
          },
        )}
      </p>
    </div>
  );
}

function TransformDiffBody({ diff }: { diff: VersionDiffResponse["diff"] }) {
  const { t: i18nT } = useI18n();
  const grouped: Record<
    TransformSectionLabel,
    {
      scalars: VersionDiffResponse["diff"]["scalar_changes"];
      namedLists: VersionDiffResponse["diff"]["named_list_diffs"];
      opaques: VersionDiffResponse["diff"]["opaque_list_changes"];
    }
  > = {
    Source: { scalars: [], namedLists: [], opaques: [] },
    Inputs: { scalars: [], namedLists: [], opaques: [] },
    Outputs: { scalars: [], namedLists: [], opaques: [] },
    Config: { scalars: [], namedLists: [], opaques: [] },
    Tests: { scalars: [], namedLists: [], opaques: [] },
    Other: { scalars: [], namedLists: [], opaques: [] },
  };
  for (const change of diff.scalar_changes) {
    grouped[transformSectionFor(change.path)].scalars.push(change);
  }
  for (const nld of diff.named_list_diffs) {
    grouped[transformSectionFor(nld.path)].namedLists.push(nld);
  }
  for (const oc of diff.opaque_list_changes) {
    grouped[transformSectionFor(oc.path)].opaques.push(oc);
  }

  return (
    <div className="max-h-[60vh] space-y-4 overflow-auto">
      {TRANSFORM_SECTION_ORDER.map((label) => {
        const bucket = grouped[label];
        const total =
          bucket.scalars.length +
          bucket.namedLists.length +
          bucket.opaques.length;
        if (total === 0) return null;
        return (
          <section
            key={label}
            data-testid={`version-diff-section-${label.toLowerCase()}`}
            className="border-border/60 rounded-md border bg-muted/10 p-2"
          >
            <h3 className="mb-2 text-caption font-semibold uppercase tracking-wide text-foreground">
              {label}
            </h3>
            {bucket.scalars.length > 0 && (
              <ul className="mb-2 space-y-1">
                {bucket.scalars.map((c) => (
                  <ScalarChangeRow key={c.path} change={c} />
                ))}
              </ul>
            )}
            {bucket.namedLists.map((nld) => (
              <NamedListDiffSection
                key={nld.path}
                nld={nld}
                headingLabel={nld.path}
                compact
              />
            ))}
            {bucket.opaques.map((oc) => (
              <OpaqueListChangeRow key={oc.path} change={oc} />
            ))}
          </section>
        );
      })}
      <p className="text-muted-foreground text-caption italic">
        {i18nT(
          "{count, plural, one {# other field unchanged.} other {# other fields unchanged.}}",
          {
            count: diff.unchanged,
          },
        )}
      </p>
    </div>
  );
}

function ScalarChangeRow({
  change,
}: {
  change: VersionDiffResponse["diff"]["scalar_changes"][number];
}) {
  return (
    <li
      className="border-border bg-muted/30 rounded-md border p-2 font-mono text-caption"
      data-testid={`version-diff-scalar-${change.path}`}
    >
      <div className="text-muted-foreground mb-0.5 text-caption uppercase">
        {change.path}
      </div>
      <div className="flex items-center gap-2">
        <span className="text-rose-400">{renderValue(change.before)}</span>
        <IconArrowRight className="text-muted-foreground h-3 w-3 shrink-0" />
        <span className="text-emerald-400">{renderValue(change.after)}</span>
      </div>
    </li>
  );
}

function NamedListDiffSection({
  nld,
  headingLabel,
  compact = false,
}: {
  nld: VersionDiffResponse["diff"]["named_list_diffs"][number];
  headingLabel: string;
  compact?: boolean;
}) {
  return (
    <section
      data-testid={`version-diff-list-${nld.path}`}
      className={compact ? "mb-1" : undefined}
    >
      {!compact && (
        <h3 className="text-muted-foreground mb-1 text-caption font-semibold uppercase tracking-wide">
          {headingLabel}
        </h3>
      )}
      <ul className="flex flex-wrap gap-1">
        {nld.added.map((a) => (
          <DiffChip
            key={`add-${a.name}`}
            icon={<IconPlus className="h-3 w-3" />}
            color="emerald"
          >
            {a.name}
          </DiffChip>
        ))}
        {nld.removed.map((r) => (
          <DiffChip
            key={`rm-${r.name}`}
            icon={<IconMinus className="h-3 w-3" />}
            color="rose"
          >
            {r.name}
          </DiffChip>
        ))}
        {nld.modified.map((m) => (
          <DiffChip
            key={`mod-${m.name}`}
            icon={<IconPencil className="h-3 w-3" />}
            color="amber"
          >
            {m.name}
          </DiffChip>
        ))}
      </ul>
    </section>
  );
}

function OpaqueListChangeRow({
  change,
}: {
  change: VersionDiffResponse["diff"]["opaque_list_changes"][number];
}) {
  const { rich: i18nRich } = useI18n();
  return (
    <section
      className="text-muted-foreground text-xs"
      data-testid={`version-diff-opaque-${change.path}`}
    >
      {i18nRich("<tag0>{value0}</tag0>: {value1} → {value2} entries", {
        value0: change.path,
        tag0: (chunks) => <span className="font-mono">{chunks}</span>,
        value1: change.before_length,
        value2: change.after_length,
      })}
    </section>
  );
}

function DiffChip({
  icon,
  color,
  children,
}: {
  icon: React.ReactNode;
  color: "emerald" | "rose" | "amber";
  children: React.ReactNode;
}) {
  const cls = {
    emerald: "bg-emerald-500/10 text-emerald-400 border-emerald-500/20",
    rose: "bg-rose-500/10 text-rose-400 border-rose-500/20",
    amber: "bg-amber-500/10 text-amber-400 border-amber-500/20",
  }[color];
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption ${cls}`}
    >
      {icon}
      {children}
    </span>
  );
}

function renderValue(value: unknown): string {
  if (value === null || value === undefined) return "(none)";
  if (typeof value === "string") return `"${value}"`;
  if (typeof value === "number" || typeof value === "boolean")
    return String(value);
  // Objects + arrays stringified compactly — the diff surface
  // is for scalar-ish changes; the full version detail is a
  // click away if the reviewer needs the full blob.
  try {
    return JSON.stringify(value);
  } catch {
    return "[complex value]";
  }
}
