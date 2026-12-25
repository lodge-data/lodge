import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { messageOf, type AccessContext } from "../api";
import {
  explainPerson,
  explainRecord,
  SPOT_CHECK_PAGE,
  type PersonSpotCheck,
  type RecordSpotCheck,
  type SpotCheck,
} from "./api";
import { reasonSentence } from "./sentences";

function ChangeBadge({ change }: { change: SpotCheck["change"] }) {
  if (change === "gains") return <Pill tone="good">{i18nT("Gains")}</Pill>;
  if (change === "loses") return <Pill tone="danger">{i18nT("Loses")}</Pill>;
  return null;
}

function CheckLine({
  name,
  check,
  onOpen,
}: {
  name: string;
  check: SpotCheck;
  onOpen?: () => void;
}) {
  return (
    <li className="flex min-w-0 flex-col gap-0.5 border-b px-2 py-1.5 last:border-b-0">
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        {onOpen ? (
          <button
            type="button"
            className="min-w-0 break-words text-left text-sm font-medium underline-offset-2 hover:underline"
            onClick={onOpen}
          >
            {name}
          </button>
        ) : (
          <span className="min-w-0 break-words text-sm font-medium">
            {name}
          </span>
        )}
        <ChangeBadge change={check.change} />
      </div>
      <span className="break-words text-xs text-muted-foreground">
        {reasonSentence(check.can_open, check.reason)}
      </span>
    </li>
  );
}

/** Who would see one record after the change, with why. */
function RecordPeople({
  context,
  changeId,
  recordId,
  onClose,
}: {
  context: AccessContext;
  changeId: string;
  recordId: string;
  onClose: () => void;
}) {
  const [check, setCheck] = useState<RecordSpotCheck | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    setCheck(null);
    setError("");
    explainRecord(context, changeId, recordId)
      .then((found) => live && setCheck(found))
      .catch((cause: unknown) => live && setError(messageOf(cause)));
    return () => {
      live = false;
    };
  }, [context, changeId, recordId]);
  return (
    <div
      className="flex min-w-0 flex-col gap-1 rounded border bg-muted/20 p-2"
      data-testid="record-spot-check"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="min-w-0 break-words text-xs font-medium">
          {check
            ? i18nT("Who can open {name} after this change", {
                name: check.record.name,
              })
            : i18nT("Who can open this record after this change")}
        </span>
        <Button size="xs" variant="ghost" onClick={onClose}>
          {i18nT("Close")}
        </Button>
      </div>
      {error ? <ErrorNote>{error}</ErrorNote> : null}
      {check ? (
        <ul className="max-h-72 overflow-y-auto rounded border bg-background">
          {check.people.map((person) => (
            <CheckLine key={person.ref} name={person.name} check={person} />
          ))}
        </ul>
      ) : null}
    </div>
  );
}

/** Every record one person would see or not see, changes first, with why. */
export function PersonRecords({
  context,
  changeId,
  person,
}: {
  context: AccessContext;
  changeId: string;
  person: { kind: string; principal_id: string };
}) {
  const [pages, setPages] = useState<PersonSpotCheck[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [record, setRecord] = useState<string | null>(null);
  const { kind, principal_id } = person;

  useEffect(() => {
    let live = true;
    setPages([]);
    setError("");
    setBusy(true);
    explainPerson(context, changeId, { kind, principal_id })
      .then((page) => live && setPages([page]))
      .catch((cause: unknown) => live && setError(messageOf(cause)))
      .finally(() => live && setBusy(false));
    return () => {
      live = false;
    };
  }, [context, changeId, kind, principal_id]);

  const records = pages.flatMap((page) => page.records);
  const total = pages[0]?.total ?? 0;

  async function more() {
    setBusy(true);
    try {
      const page = await explainPerson(
        context,
        changeId,
        { kind, principal_id },
        records.length,
      );
      setPages((current) => [...current, page]);
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="flex min-w-0 flex-col gap-2"
      data-testid="person-spot-check"
    >
      {error ? <ErrorNote>{error}</ErrorNote> : null}
      {records.length > 0 ? (
        <ul className="max-h-72 overflow-y-auto rounded border bg-background">
          {records.map((item) => (
            <CheckLine
              key={item.id}
              name={item.name}
              check={item}
              onOpen={() => setRecord(item.id)}
            />
          ))}
        </ul>
      ) : null}
      {records.length < total ? (
        <Button
          size="xs"
          variant="outline"
          disabled={busy}
          onClick={() => void more()}
        >
          {i18nT("Show {count} more", {
            count: Math.min(SPOT_CHECK_PAGE, total - records.length),
          })}
        </Button>
      ) : null}
      {record ? (
        <RecordPeople
          context={context}
          changeId={changeId}
          recordId={record}
          onClose={() => setRecord(null)}
        />
      ) : null}
    </div>
  );
}
