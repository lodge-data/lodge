import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { IconCircleCheck } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";
import {
  attentionTitle,
  changeAttention,
  runHref,
  type AttentionItem,
  type AttentionState,
  type RunAttention,
  type Translate,
} from "./runAttention";
import { RunHealthRow, RunHealthSection, RunTime } from "./RunHealthRow";
import {
  attentionStatus,
  groupAttention,
  kindIcon,
  kindLabel,
  type AttentionGroup,
} from "./runHealthText";

type Change = (action: "dismiss" | "restore", keys: string[]) => void;

function itemHref(projectId: string, item: AttentionItem): string | null {
  return runHref(projectId, item.kind, item.run_id, item.source_id);
}

function actionLabel(item: AttentionItem, i18nT: Translate): string {
  if (item.needs_reconnect) return i18nT("Reconnect");
  if (item.kind === "connection") return i18nT("Open connection");
  return i18nT("Open run");
}

function ChangeButton({
  state,
  keys,
  label,
  busy,
  onChange,
}: {
  state: AttentionState;
  keys: string[];
  label?: string;
  busy: boolean;
  onChange: Change;
}) {
  const { t: i18nT } = useI18n();
  const restore = state === "dismissed";
  return (
    <Button
      type="button"
      size="xs"
      variant="ghost"
      disabled={busy}
      onClick={() => onChange(restore ? "restore" : "dismiss", keys)}
    >
      {label ?? (restore ? i18nT("Restore") : i18nT("Dismiss"))}
    </Button>
  );
}

/** Every source in a group, each with its own link and dismiss action. */
function GroupMembers({
  projectId,
  group,
  canDismiss,
  busy,
  onChange,
}: {
  projectId: string;
  group: AttentionGroup;
  canDismiss: boolean;
  busy: boolean;
  onChange: Change;
}) {
  const { t: i18nT } = useI18n();
  return (
    <ul className="divide-y divide-border/60 rounded-lg border border-border/60">
      {group.items.map((item) => {
        const href = itemHref(projectId, item);
        const name = item.label ?? kindLabel(item.kind, i18nT);
        return (
          <li
            key={item.source_key}
            className="flex flex-wrap items-center gap-x-2 gap-y-1 px-2.5 py-1.5 text-label"
          >
            <span className="min-w-0 flex-1 break-words">
              {href ? (
                <Link
                  to={href}
                  className="font-medium hover:text-primary hover:underline"
                >
                  {name}
                </Link>
              ) : (
                name
              )}
            </span>
            <RunTime value={item.occurred_at} />
            {canDismiss && (
              <ChangeButton
                state={item.state}
                keys={[item.source_key]}
                busy={busy}
                onChange={onChange}
              />
            )}
          </li>
        );
      })}
    </ul>
  );
}

function AttentionGroupRow({
  projectId,
  group,
  canDismiss,
  busy,
  onChange,
}: {
  projectId: string;
  group: AttentionGroup;
  canDismiss: boolean;
  busy: boolean;
  onChange: Change;
}) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState(false);
  const [showDetail, setShowDetail] = useState(false);
  const [first] = group.items;
  const count = group.items.length;
  const single = count === 1;
  const status = attentionStatus(first, i18nT);
  const href = single ? itemHref(projectId, first) : null;
  const detail = single ? first.detail : null;
  const kind = kindLabel(group.kind, i18nT);
  const keys = group.items.map((item) => item.source_key);
  return (
    <RunHealthRow
      icon={kindIcon(group.kind)}
      tone={first.state === "active" ? "danger" : "default"}
      title={single ? (first.label ?? kind) : kind}
      status={
        <>
          {single && first.label && (
            <span className="text-caption text-muted-foreground">{kind}</span>
          )}
          <Pill tone={first.state === "active" ? status.tone : "neutral"}>
            {status.label}
          </Pill>
          {!single && (
            <Pill>
              {i18nT("{count, plural, one {# source} other {# sources}}", {
                count,
              })}
            </Pill>
          )}
        </>
      }
      time={<RunTime value={first.occurred_at} />}
      meta={group.headline}
      actions={
        <>
          {href && (
            <Button asChild size="xs" variant="outline">
              <Link to={href}>{actionLabel(first, i18nT)}</Link>
            </Button>
          )}
          {detail && (
            <Button
              type="button"
              size="xs"
              variant="ghost"
              aria-expanded={showDetail}
              onClick={() => setShowDetail((value) => !value)}
            >
              {showDetail ? i18nT("Hide details") : i18nT("Details")}
            </Button>
          )}
          {!single && (
            <Button
              type="button"
              size="xs"
              variant="outline"
              aria-expanded={expanded}
              onClick={() => setExpanded((value) => !value)}
            >
              {expanded
                ? i18nT("Hide the list")
                : i18nT("Show all {count}", { count })}
            </Button>
          )}
          {canDismiss && (
            <ChangeButton
              state={first.state}
              keys={keys}
              busy={busy}
              onChange={onChange}
              label={
                single
                  ? undefined
                  : first.state === "dismissed"
                    ? i18nT("Restore all {count}", { count })
                    : i18nT("Dismiss all {count}", { count })
              }
            />
          )}
        </>
      }
    >
      {detail && showDetail && (
        <pre className="whitespace-pre-wrap break-words rounded-md bg-muted/50 px-2.5 py-1.5 font-mono text-caption text-muted-foreground">
          {detail}
        </pre>
      )}
      {expanded && (
        <GroupMembers
          projectId={projectId}
          group={group}
          canDismiss={canDismiss}
          busy={busy}
          onChange={onChange}
        />
      )}
    </RunHealthRow>
  );
}

function AttentionSection({
  id,
  projectId,
  title,
  description,
  items,
  state,
  canDismiss,
  collapsible,
  empty,
  busy,
  onChange,
}: {
  id: string;
  projectId: string;
  title: string;
  description?: string;
  items: AttentionItem[];
  state: AttentionState;
  canDismiss: boolean;
  collapsible: boolean;
  empty?: string;
  busy: boolean;
  onChange: Change;
}) {
  const { t: i18nT, formatCompactNumber } = useI18n();
  const [open, setOpen] = useState(!collapsible);
  const groups = useMemo(() => groupAttention(items, i18nT), [items, i18nT]);
  const restore = state === "dismissed";
  return (
    <RunHealthSection
      labelledBy={id}
      title={title}
      count={
        <Pill tone={state === "active" && items.length ? "danger" : "neutral"}>
          {formatCompactNumber(items.length)}
        </Pill>
      }
      description={description}
      actions={
        <>
          {canDismiss && items.length > 0 && (
            <ChangeButton
              state={state}
              keys={items.map((item) => item.source_key)}
              busy={busy}
              onChange={onChange}
              label={restore ? i18nT("Restore all") : i18nT("Dismiss all")}
            />
          )}
          {collapsible && (
            <Button
              type="button"
              size="xs"
              variant="outline"
              aria-expanded={open}
              aria-controls={`${id}-list`}
              onClick={() => setOpen((value) => !value)}
            >
              {open ? i18nT("Hide") : i18nT("Show")}
            </Button>
          )}
        </>
      }
    >
      {open &&
        (groups.length ? (
          <ul id={`${id}-list`}>
            {groups.map((group) => (
              <AttentionGroupRow
                key={group.key}
                projectId={projectId}
                group={group}
                canDismiss={canDismiss}
                busy={busy}
                onChange={onChange}
              />
            ))}
          </ul>
        ) : (
          <p className="flex items-center gap-2 px-4 py-3 text-label text-muted-foreground">
            <IconCircleCheck size={15} aria-hidden />
            {empty}
          </p>
        ))}
    </RunHealthSection>
  );
}

/** Failing background work, first in the run health panel. */
export function RunAttentionList({
  projectId,
  attention,
}: {
  projectId: string;
  attention: RunAttention;
}) {
  const { t: i18nT } = useI18n();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const { data, error, reload } = attention;
  if (!data && !error)
    return (
      <section
        role="status"
        aria-label={i18nT("Loading tasks that need attention")}
        className="space-y-2"
      >
        <Skeleton className="h-4 w-40" />
        <Skeleton className="h-14 w-full rounded-xl" />
        <Skeleton className="h-14 w-full rounded-xl" />
      </section>
    );
  if (!data) return null;

  const change: Change = (action, keys) => {
    setBusy(true);
    setFailure("");
    changeAttention(projectId, action, keys)
      .then(() => reload())
      .catch((cause: unknown) => setFailure(String(cause)))
      .finally(() => setBusy(false));
  };
  const byState = (state: AttentionState) =>
    data.items.filter((item) => item.state === state);
  const active = byState("active");
  const older = byState("older");
  const dismissed = byState("dismissed");
  const shared = {
    projectId,
    canDismiss: data.can_dismiss,
    busy,
    onChange: change,
  };
  return (
    <div className="space-y-3">
      <AttentionSection
        {...shared}
        id="run-attention-active"
        state="active"
        title={
          active.length
            ? attentionTitle(active.length, i18nT)
            : i18nT("Needs attention")
        }
        items={active}
        collapsible={false}
        empty={
          data.items.length
            ? i18nT("Nothing new needs attention.")
            : i18nT("Nothing is failing right now.")
        }
      />
      {older.length > 0 && (
        <AttentionSection
          {...shared}
          id="run-attention-older"
          state="older"
          title={i18nT("Older")}
          description={i18nT(
            "{days, plural, one {These have not run in over # day and don't count toward the badge.} other {These have not run in over # days and don't count toward the badge.}}",
            { days: data.stale_after_days },
          )}
          items={older}
          collapsible
        />
      )}
      {dismissed.length > 0 && (
        <AttentionSection
          {...shared}
          id="run-attention-dismissed"
          state="dismissed"
          title={i18nT("Dismissed")}
          description={i18nT("Hidden until they fail again.")}
          items={dismissed}
          collapsible
        />
      )}
      <ErrorNote>{failure}</ErrorNote>
    </div>
  );
}
