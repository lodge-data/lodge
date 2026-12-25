import { useState } from "react";
import { IconArrowRight } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { defineSourceText as i18nT } from "@/lib/i18n";
import type { AccessContext } from "../api";
import type { ChangePreview, PersonChange, PersonGroupChange } from "./api";
import { AccessMeter, MeterLegend } from "./AccessMeter";
import { meterParts } from "./meterParts";
import { changeSentence, groupOf } from "./sentences";
import { PersonRecords } from "./SpotChecks";
import { emptySubject } from "@/modules/viewAs/api";
import { initials } from "@/modules/viewAs/personaCheckText";
import { useViewAsLauncher } from "@/modules/viewAs/useViewAsLauncher";

function PersonRow({
  context,
  changeId,
  person,
  preview,
  canCheck,
  canView,
}: {
  context: AccessContext;
  changeId: string;
  person: PersonChange;
  preview: ChangePreview;
  canCheck: boolean;
  canView: boolean;
}) {
  const [open, setOpen] = useState(false);
  const label = person.role
    ? i18nT("{name} ({role})", { name: person.name, role: person.role })
    : person.name;
  return (
    <li
      className="flex min-w-0 flex-col gap-2.5 rounded-lg border border-border/60 bg-surface-sunken px-3 py-2.5"
      data-testid="change-person"
    >
      <div className="flex min-w-0 items-center gap-2.5">
        <span
          aria-hidden
          className="inline-flex size-7 shrink-0 items-center justify-center rounded-full bg-surface-active text-caption font-semibold text-primary"
        >
          {initials(person.name)}
        </span>
        <div className="flex min-w-0 flex-col">
          <span className="break-words text-sm font-medium text-foreground">
            {person.name}
          </span>
          {person.role ? (
            <span className="text-caption text-muted-foreground">
              {person.role}
            </span>
          ) : null}
        </div>
      </div>
      {Object.entries(person.groups).map(([key, counts]) => {
        const group = groupOf(preview.groups, key);
        return (
          <div key={key} className="flex min-w-0 flex-col gap-1.5">
            <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-3">
              <span className="break-words text-xs text-muted-foreground">
                {group.plural}
              </span>
              <BeforeAfter counts={counts} />
            </div>
            <AccessMeter
              counts={counts}
              label={changeSentence(label, counts, group)}
            />
            <MeterLegend parts={meterParts(counts)} />
          </div>
        );
      })}
      {canCheck || canView ? (
        <div className="flex flex-wrap items-center gap-1">
          {canCheck ? (
            <Button
              size="xs"
              variant="ghost"
              onClick={() => setOpen((value) => !value)}
              className="rounded-md text-muted-foreground"
            >
              {open ? i18nT("Hide records") : i18nT("Check their records")}
            </Button>
          ) : null}
          {/* A guest reads only through an app, so guests are viewed from the View as tab. */}
          {canView && person.kind === "user" ? (
            <ViewAsNow context={context} person={person} />
          ) : null}
        </div>
      ) : null}
      {open ? (
        <PersonRecords
          context={context}
          changeId={changeId}
          person={{ kind: person.kind, principal_id: person.principal_id }}
        />
      ) : null}
    </li>
  );
}

/** "8 → 4 of 8", or "8 of 8" when the count stays. */
function BeforeAfter({ counts }: { counts: PersonGroupChange }) {
  const moved = counts.before !== counts.after;
  return (
    <span className="flex shrink-0 items-center gap-1.5 tabular-nums">
      {moved ? (
        <>
          <span className="text-sm text-muted-foreground">{counts.before}</span>
          <IconArrowRight
            aria-label={i18nT("then")}
            size={12}
            className="text-muted-foreground"
          />
        </>
      ) : null}
      <span className="text-lg font-semibold leading-none text-foreground">
        {counts.after}
      </span>
      <span className="text-caption text-muted-foreground">
        {i18nT("of {total}", { total: counts.total })}
      </span>
    </span>
  );
}

/** Start viewing the project as this person, as access stands today. */
function ViewAsNow({
  context,
  person,
}: {
  context: AccessContext;
  person: PersonChange;
}) {
  const launcher = useViewAsLauncher(context);
  return (
    <>
      <Button
        size="xs"
        variant="ghost"
        disabled={launcher.busy}
        onClick={() =>
          void launcher.launch({
            subject: {
              ...emptySubject("user"),
              subject_id: person.principal_id,
            },
          })
        }
      >
        {i18nT("View as {name} now", { name: person.name })}
      </Button>
      {launcher.error ? (
        <span className="text-xs text-destructive">{launcher.error}</span>
      ) : null}
    </>
  );
}

/** Per person, what they see before and after, changed people first. */
export function ChangePeople({
  context,
  changeId,
  preview,
  canCheck,
  canView = false,
}: {
  context: AccessContext;
  changeId: string;
  preview: ChangePreview;
  canCheck: boolean;
  /** Whether the reader may view the project as each person, as it is now. */
  canView?: boolean;
}) {
  const [showSame, setShowSame] = useState(false);
  const changed = preview.people.filter((person) => person.changed);
  const same = preview.people.filter((person) => !person.changed);
  const row = (person: PersonChange) => (
    <PersonRow
      key={person.ref}
      context={context}
      changeId={changeId}
      person={person}
      preview={preview}
      canCheck={canCheck}
      canView={canView}
    />
  );
  return (
    <div className="flex min-w-0 flex-col gap-2">
      {changed.length > 0 ? (
        <ul
          className="m-0 flex list-none flex-col gap-1.5 p-0"
          aria-label={i18nT("People this changes")}
        >
          {changed.map(row)}
        </ul>
      ) : (
        <p className="text-xs text-muted-foreground">
          {i18nT("No one sees a different set of records after this change.")}
        </p>
      )}
      {same.length > 0 ? (
        <div className="flex min-w-0 flex-col gap-1">
          <Button
            size="xs"
            variant="ghost"
            className="self-start"
            onClick={() => setShowSame((value) => !value)}
          >
            {showSame
              ? i18nT("Hide people this does not change")
              : i18nT(
                  "Show {count, plural, one {# person} other {# people}} this does not change",
                  {
                    count: same.length,
                  },
                )}
          </Button>
          {showSame ? (
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
              {same.map(row)}
            </ul>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
