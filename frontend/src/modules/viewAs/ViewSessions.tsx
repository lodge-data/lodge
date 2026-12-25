import { Fragment, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { dataTable } from "@/components/ui/data-list";
import { ErrorNote } from "@/components/ui/section";
import {
  defineSourceText as i18nT,
  formatDateTime,
  getActiveLocale,
} from "@/lib/i18n";
import { messageOf, type AccessContext } from "@/modules/admin/dataAccess/api";
import { listEvents, type ViewEvent, type ViewSession } from "./api";

function SessionEvents({
  context,
  sessionId,
}: {
  context: AccessContext;
  sessionId: string;
}) {
  const [events, setEvents] = useState<ViewEvent[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    listEvents(context, sessionId)
      .then((data) => {
        if (!live) return;
        setEvents(data.events);
        setTotal(data.total);
      })
      .catch((e) => {
        if (live) setError(messageOf(e));
      });
    return () => {
      live = false;
    };
  }, [context, sessionId]);
  if (error) return <ErrorNote>{error}</ErrorNote>;
  if (events === null)
    return (
      <p className="text-xs text-muted-foreground" role="status">
        {i18nT("Loading requests")}
      </p>
    );
  if (events.length === 0)
    return (
      <p className="text-xs text-muted-foreground">
        {i18nT("No requests were made in this session.")}
      </p>
    );
  return (
    <div className="flex flex-col gap-1">
      <ul className="max-h-64 overflow-y-auto rounded border bg-background text-xs">
        {events.map((event, index) => (
          <li
            key={`${event.at}:${index}`}
            className="flex min-w-0 flex-wrap gap-x-3 border-b px-2 py-1 last:border-b-0"
          >
            <span className="tabular-nums text-muted-foreground">
              {formatDateTime(event.at, getActiveLocale(), {
                timeStyle: "medium",
              })}
            </span>
            <span className="font-mono">{event.method}</span>
            <span className="min-w-0 flex-1 break-all font-mono">
              {event.path}
            </span>
            {event.refused ? (
              <span className="text-destructive">
                {i18nT("Refused: could not {what}", {
                  what: event.detail.refused ?? i18nT("change anything"),
                })}
              </span>
            ) : null}
          </li>
        ))}
      </ul>
      {total > events.length ? (
        <p className="text-xs text-muted-foreground">
          {i18nT("Showing the latest {shown} of {total} requests.", {
            shown: events.length,
            total,
          })}
        </p>
      ) : null}
    </div>
  );
}

/** Every view-as session of the project, with every request it made. */
export function ViewSessions({
  context,
  sessions,
}: {
  context: AccessContext;
  sessions: ViewSession[];
}) {
  const [open, setOpen] = useState<string | null>(null);
  if (sessions.length === 0)
    return (
      <p className="text-xs text-muted-foreground">
        {i18nT("No one has viewed this project as someone else yet.")}
      </p>
    );
  return (
    <table className={dataTable.root} aria-label={i18nT("View-as sessions")}>
      <thead className={dataTable.head}>
        <tr>
          <th className={dataTable.th}>{i18nT("Viewed as")}</th>
          <th className={dataTable.th}>{i18nT("Started")}</th>
          <th className={dataTable.th}>{i18nT("State")}</th>
          <th className={dataTable.th}>{i18nT("Requests")}</th>
        </tr>
      </thead>
      <tbody>
        {sessions.map((session) => (
          <Fragment key={session.id}>
            <tr className={dataTable.row}>
              <td className={dataTable.td}>{session.label}</td>
              <td className={`${dataTable.td} tabular-nums`}>
                {formatDateTime(session.started_at, getActiveLocale(), {
                  dateStyle: "medium",
                  timeStyle: "short",
                })}
              </td>
              <td className={dataTable.td}>
                {session.ended_at
                  ? i18nT("Ended")
                  : new Date(session.expires_at) <= new Date()
                    ? i18nT("Expired")
                    : session.status === "ready"
                      ? i18nT("Active")
                      : session.status === "preparing"
                        ? i18nT("Preparing")
                        : i18nT("Could not be prepared")}
              </td>
              <td className={dataTable.td}>
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() =>
                    setOpen((current) =>
                      current === session.id ? null : session.id,
                    )
                  }
                >
                  {open === session.id
                    ? i18nT("Hide")
                    : i18nT(
                        "{count, plural, one {# request} other {# requests}}",
                        {
                          count: session.requests ?? 0,
                        },
                      )}
                </Button>
              </td>
            </tr>
            {open === session.id ? (
              <tr>
                <td colSpan={4} className="px-3 py-2">
                  <SessionEvents context={context} sessionId={session.id} />
                </td>
              </tr>
            ) : null}
          </Fragment>
        ))}
      </tbody>
    </table>
  );
}
