import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { ErrorNote } from "@/components/ui/section";
import { defineSourceText as i18nT } from "@/lib/i18n";
import type { AccessContext } from "../api";
import type { LivePerson, LiveSummary, WhoSeesWhatResult } from "./api";
import { groupOf, liveSentence, reasonSentence } from "./sentences";
import { useLiveRead } from "./useLiveRead";

function Settling({ result }: { result: WhoSeesWhatResult }) {
  if (result.rules_applying === 0 && result.records_on_hold === 0) return null;
  return (
    <p className="text-xs text-muted-foreground">
      {i18nT(
        "Access is still being updated after a recent change, so some of this may shift.",
      )}
    </p>
  );
}

/** One record: who can open it right now, with why. */
function LiveRecord({
  context,
  recordId,
}: {
  context: AccessContext;
  recordId: string;
}) {
  const read = useLiveRead(context);
  const { start } = read;
  useEffect(() => {
    void start({ view: "record", record_id: recordId });
  }, [start, recordId]);
  const view = read.result?.view === "record" ? read.result : undefined;
  return (
    <div
      className="flex flex-col gap-1 rounded border bg-muted/20 p-2"
      data-testid="live-record"
    >
      {read.busy ? (
        <span className="text-xs text-muted-foreground">
          {i18nT("Checking")}
        </span>
      ) : null}
      {read.error ? <ErrorNote>{read.error}</ErrorNote> : null}
      {view?.record ? (
        <span className="text-xs font-medium">
          {i18nT("Who can open {name} now", { name: view.record.name })}
        </span>
      ) : null}
      <ul className="max-h-72 overflow-y-auto">
        {(view?.people ?? []).map((person) => (
          <li key={person.ref} className="break-words py-0.5 text-xs">
            <span className="font-medium">{person.name}</span>{" "}
            {reasonSentence(person.can_open, person.reason)}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** One person: every record and whether they can open it now, with why. */
function LivePersonRecords({
  context,
  person,
}: {
  context: AccessContext;
  person: LivePerson;
}) {
  const read = useLiveRead(context);
  const { start } = read;
  const [record, setRecord] = useState<string | null>(null);
  const { kind, principal_id } = person;
  const records = read.result?.view === "person" ? read.result.records : [];
  useEffect(() => {
    void start({ view: "person", principal_kind: kind, principal_id });
  }, [start, kind, principal_id]);
  return (
    <div className="flex flex-col gap-1" data-testid="live-person">
      {read.busy ? (
        <span className="text-xs text-muted-foreground">
          {i18nT("Checking")}
        </span>
      ) : null}
      {read.error ? <ErrorNote>{read.error}</ErrorNote> : null}
      <ul className="max-h-72 overflow-y-auto rounded border bg-background">
        {records.map((item) => (
          <li
            key={item.id}
            className="flex flex-col border-b px-2 py-1 last:border-b-0"
          >
            <button
              type="button"
              className="self-start break-words text-left text-sm font-medium hover:underline"
              onClick={() => setRecord(item.id)}
            >
              {item.name}
            </button>
            <span className="break-words text-xs text-muted-foreground">
              {reasonSentence(item.can_open, item.reason)}
            </span>
          </li>
        ))}
      </ul>
      {record ? (
        <LiveRecord key={record} context={context} recordId={record} />
      ) : null}
    </div>
  );
}

function PersonLine({
  context,
  person,
  result,
}: {
  context: AccessContext;
  person: LivePerson;
  result: LiveSummary;
}) {
  const [open, setOpen] = useState(false);
  return (
    <li className="flex flex-col gap-1 border-b px-2 py-2 last:border-b-0">
      {/* With no restricting rule there is no sentence to carry the name. */}
      {Object.keys(person.groups).length === 0 ? (
        <span className="break-words text-sm" data-testid="person-name">
          {person.role
            ? i18nT("{name} ({role})", { name: person.name, role: person.role })
            : person.name}
        </span>
      ) : null}
      {Object.entries(person.groups).map(([key, counts]) => (
        <span key={key} className="break-words text-sm">
          {liveSentence(
            person.name,
            counts.count,
            counts.total,
            groupOf(result.groups, key),
          )}
        </span>
      ))}
      <div>
        <Button
          size="xs"
          variant="ghost"
          onClick={() => setOpen((value) => !value)}
        >
          {open ? i18nT("Hide records") : i18nT("Check their records")}
        </Button>
      </div>
      {open ? <LivePersonRecords context={context} person={person} /> : null}
    </li>
  );
}

/** Who can open what right now, per person, read from what the database enforces. */
export function LiveAccess({ context }: { context: AccessContext }) {
  const read = useLiveRead(context);
  const summary = read.result?.view === "summary" ? read.result : undefined;
  return (
    <section
      className="flex min-w-0 flex-col gap-2"
      aria-label={i18nT("Who sees what now")}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-medium">{i18nT("Who sees what now")}</h3>
        <Button
          size="sm"
          variant="outline"
          disabled={read.busy}
          onClick={() => void read.start({ view: "summary" })}
        >
          {read.busy
            ? i18nT("Checking")
            : read.result
              ? i18nT("Check again")
              : i18nT("Check")}
        </Button>
      </div>
      {read.error ? <ErrorNote>{read.error}</ErrorNote> : null}
      {read.result ? <Settling result={read.result} /> : null}
      {summary && summary.warnings.length > 0 ? (
        <ul
          className="flex flex-col gap-1 rounded border border-destructive/40 bg-destructive/5 p-2"
          aria-label={i18nT("Rules giving nobody access")}
        >
          {summary.warnings.map((warning, index) => (
            <li
              key={`${warning.code}:${index}`}
              className="break-words text-sm text-destructive"
            >
              {warning.message}
            </li>
          ))}
        </ul>
      ) : null}
      {read.result && read.result.groups.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "No rule restricts any records in this project, so everyone in it sees every record.",
          )}
        </p>
      ) : null}
      {summary && summary.people.length > 0 ? (
        <ul className="rounded border bg-background">
          {summary.people.map((person) => (
            <PersonLine
              key={person.ref}
              context={context}
              person={person}
              result={summary}
            />
          ))}
        </ul>
      ) : null}
    </section>
  );
}
