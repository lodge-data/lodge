import { IconArchive, IconMessage, IconPlus } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { formatRelative } from "@/modules/workspace/format";
import type { WorkspaceSnapshot } from "@/modules/workspace-hub/api";
import type { ConversationSummary } from "@/providers/ConversationsProvider";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

export function WorkspaceHubConversations({
  convs,
  onResume,
  onNew,
  opening,
}: {
  convs: ConversationSummary[] | null;
  onResume: (c: ConversationSummary) => void;
  onNew: () => void;
  opening: boolean;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <section className="flex flex-col gap-3">
      <header className="flex items-center justify-between">
        <h2 className="text-meta font-semibold tracking-tight">
          {i18nRich("Linked chats")}
          {convs && convs.length > 0 ? (
            <span className="text-muted-foreground ml-1.5 font-normal">
              ({convs.length})
            </span>
          ) : null}
        </h2>
      </header>
      {convs === null ? (
        <HistoryRowsSkeleton rows={3} />
      ) : convs.length === 0 ? (
        <div className="border-border text-muted-foreground rounded-md border border-dashed p-6 text-center text-sm">
          <IconMessage className="mx-auto mb-2 h-5 w-5 opacity-60" />
          {i18nRich(
            "No chats yet — start one to begin working on this workspace.",
          )}
          <div className="mt-3">
            <Button onClick={onNew} disabled={opening} size="sm">
              <IconPlus className="mr-1 h-3.5 w-3.5" />
              {opening ? i18nT("Opening…") : i18nT("New chat")}
            </Button>
          </div>
        </div>
      ) : (
        <ul className="flex max-h-[24rem] flex-col gap-1.5 overflow-auto pr-1">
          {convs.map((c) => (
            <li key={c.id}>
              <button
                type="button"
                onClick={() => onResume(c)}
                className="border-border bg-card hover:border-foreground/30 flex w-full items-center justify-between gap-3 rounded-md border px-3 py-2 text-left text-sm transition-colors"
                data-testid="hub-chat-row"
                data-conversation-id={c.id}
              >
                <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <div className="flex items-center gap-2">
                    <span className="truncate font-medium">
                      {c.title ?? i18nT("Untitled chat")}
                    </span>
                    {c.starred && <span className="text-amber-400">★</span>}
                  </div>
                  <div className="text-muted-foreground flex items-center gap-2 text-caption">
                    {c.message_count != null && (
                      <span className="tabular-nums">
                        {i18nRich("{value0} messages", {
                          value0:
                            c.message_count.toLocaleString(getActiveLocale()),
                        })}
                      </span>
                    )}
                    {c.last_message_at && (
                      <>
                        <span aria-hidden>·</span>
                        <span>
                          {i18nRich("last reply {value0}", {
                            value0: formatRelative(c.last_message_at),
                          })}
                        </span>
                      </>
                    )}
                    {!c.last_message_at && c.created_at && (
                      <span>
                        {i18nRich("created {value0}", {
                          value0: formatRelative(c.created_at),
                        })}
                      </span>
                    )}
                  </div>
                </div>
                <span className="text-muted-foreground text-xs">
                  {i18nT("Resume →")}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function WorkspaceHubSnapshotHistory({
  snapshots,
}: {
  snapshots: WorkspaceSnapshot[] | null;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <section className="flex flex-col gap-3">
      <header className="flex items-center justify-between">
        <h2 className="text-meta font-semibold tracking-tight">
          {i18nRich("Snapshot history")}
          {snapshots && snapshots.length > 0 ? (
            <span className="text-muted-foreground ml-1.5 font-normal">
              ({snapshots.length})
            </span>
          ) : null}
        </h2>
      </header>
      {snapshots === null ? (
        <HistoryRowsSkeleton rows={4} compact />
      ) : snapshots.length === 0 ? (
        <div className="border-border text-muted-foreground rounded-md border border-dashed p-4 text-center text-xs">
          <IconArchive className="mx-auto mb-1 h-4 w-4 opacity-60" />
          {i18nRich(
            "No snapshots yet — they accumulate as the workspace evolves.",
          )}
        </div>
      ) : (
        <ul className="border-border bg-card flex max-h-72 flex-col overflow-y-auto rounded-md border">
          {snapshots.map((s, i) => (
            <li
              key={s.id}
              className={`flex items-center justify-between gap-3 px-3 py-1.5 text-xs ${i > 0 ? "border-t" : ""}`}
              data-testid="hub-snapshot-row"
            >
              <span className="text-foreground tabular-nums">
                {new Date(s.created_at).toLocaleString(getActiveLocale())}
              </span>
              <span className="text-muted-foreground">
                {s.conversation_id ? i18nT("from chat") : i18nT("manual")}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function HistoryRowsSkeleton({
  rows,
  compact = false,
}: {
  rows: number;
  compact?: boolean;
}) {
  return (
    <div
      className="border-border bg-card flex max-h-72 flex-col overflow-hidden rounded-md border"
      aria-hidden="true"
      data-testid="workspace-hub-history-skeleton"
    >
      {Array.from({ length: rows }).map((_, index) => (
        <div
          key={index}
          className={`flex items-center justify-between gap-3 px-3 ${compact ? "py-1.5" : "py-2"} ${
            index > 0 ? "border-t" : ""
          }`}
        >
          <div className="grid min-w-0 flex-1 gap-1.5">
            <div
              className={`animate-pulse rounded-sm border border-border/30 bg-muted/80 ${
                index % 2 ? "h-3 w-1/2" : "h-3 w-2/3"
              }`}
            />
            {!compact ? (
              <div
                className={`animate-pulse rounded-sm border border-border/30 bg-muted/80 ${
                  index % 2 ? "h-2.5 w-2/3" : "h-2.5 w-5/6"
                }`}
              />
            ) : null}
          </div>
          <div className="h-3 w-14 animate-pulse rounded-sm border border-border/30 bg-muted/80" />
        </div>
      ))}
    </div>
  );
}
