import { useCallback, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, fieldClass } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { ErrorNote, Section } from "@/components/ui/section";
import { defineSourceText as i18nT } from "@/lib/i18n";
import {
  messageOf,
  type AccessContext,
  type Options,
} from "@/modules/admin/dataAccess/api";
import {
  deletePersona,
  emptySubject,
  listPersonas,
  listSessions,
  savePersona,
  type LinkedGuest,
  type Persona,
  type Subject,
  type ViewSession,
} from "./api";
import type { Opening } from "./launchTab";
import { PersonaCompare } from "./PersonaCompare";
import { SubjectEditor, type LinkedRecord } from "./SubjectEditor";
import { useViewAsLauncher } from "./useViewAsLauncher";
import { ViewSessions } from "./ViewSessions";

interface Draft {
  id: string | null;
  name: string;
  subject: Subject;
  linked: LinkedRecord[];
}

const newDraft = (): Draft => ({
  id: null,
  name: "",
  subject: emptySubject("hypothetical_member"),
  linked: [],
});

function PersonaRow({
  persona,
  editable,
  chosen,
  busy,
  onChoose,
  onView,
  onEdit,
  onDelete,
}: {
  persona: Persona;
  editable: boolean;
  chosen: boolean;
  busy: boolean;
  onChoose: (chosen: boolean) => void;
  onView: () => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  return (
    <li
      className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 border-b px-3 py-2 last:border-b-0"
      data-testid="persona"
    >
      <input
        type="checkbox"
        aria-label={i18nT("Compare {name}", { name: persona.name })}
        checked={chosen}
        disabled={Boolean(persona.problem)}
        onChange={(event) => onChoose(event.target.checked)}
      />
      <div className="min-w-0 flex-1">
        <div className="break-words text-sm font-medium">{persona.name}</div>
        <div className="break-words text-xs text-muted-foreground">
          {persona.problem ?? persona.label}
        </div>
      </div>
      {editable ? (
        <>
          <Button
            size="xs"
            onClick={onView}
            disabled={busy || Boolean(persona.problem)}
          >
            {persona.subject.publication_id
              ? i18nT("Open the app as them")
              : i18nT("View as")}
          </Button>
          <Button size="xs" variant="ghost" onClick={onEdit} disabled={busy}>
            {i18nT("Edit")}
          </Button>
          <Button size="xs" variant="ghost" onClick={onDelete} disabled={busy}>
            {i18nT("Remove")}
          </Button>
        </>
      ) : null}
    </li>
  );
}

function GuestRow({
  guest,
  apps,
  editable,
  busy,
  onOpen,
}: {
  guest: LinkedGuest;
  apps: { id: string; name: string }[];
  editable: boolean;
  busy: boolean;
  onOpen: (publicationId: string) => void;
}) {
  return (
    <li
      className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 border-b px-3 py-2 last:border-b-0"
      data-testid="linked-guest"
    >
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2 break-words text-sm font-medium">
          {guest.name}
          <Pill>
            {guest.status === "invited"
              ? i18nT("Not signed in yet")
              : i18nT("Signed in")}
          </Pill>
        </div>
        <div className="break-words text-xs text-muted-foreground">
          {i18nT("Linked to {records}", { records: guest.records.join(", ") })}
        </div>
      </div>
      {editable
        ? apps.map((app) => (
            <Button
              key={app.id}
              size="xs"
              disabled={busy}
              onClick={() => onOpen(app.id)}
            >
              {apps.length === 1
                ? i18nT("Open the app as them")
                : i18nT("Open {app} as them", { app: app.name })}
            </Button>
          ))
        : null}
    </li>
  );
}

/** Save people to view the project as, compare them, and see every session. */
export function ViewAsPanel({
  context,
  options,
  editable,
  check,
}: {
  context: AccessContext;
  options: Options;
  editable: boolean;
  check: boolean;
}) {
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [limit, setLimit] = useState(0);
  const [compareLimit, setCompareLimit] = useState(0);
  const [sessions, setSessions] = useState<ViewSession[]>([]);
  const [apps, setApps] = useState<{ id: string; name: string }[]>([]);
  const [guests, setGuests] = useState<LinkedGuest[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [compared, setCompared] = useState<Persona[]>([]);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const launcher = useViewAsLauncher(context);

  const reload = useCallback(async () => {
    const [saved, recent] = await Promise.all([
      listPersonas(context),
      listSessions(context),
    ]);
    setPersonas(saved.personas);
    setLimit(saved.max);
    setCompareLimit(saved.compare_max);
    setSessions(recent.sessions);
    setApps(recent.apps);
    setGuests(recent.guests);
  }, [context]);

  useEffect(() => {
    reload().catch((e) => setError(messageOf(e)));
  }, [reload]);

  const save = async () => {
    if (!draft) return;
    setSaving(true);
    setError("");
    try {
      await savePersona(
        context,
        { name: draft.name, subject: draft.subject },
        draft.id ?? undefined,
      );
      setDraft(null);
      await reload();
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (persona: Persona) => {
    setError("");
    try {
      await deletePersona(context, persona.id);
      setChosen((current) => current.filter((id) => id !== persona.id));
      await reload();
    } catch (e) {
      setError(messageOf(e));
    }
  };

  const appName = (publicationId: string) =>
    apps.find((app) => app.id === publicationId)?.name ?? i18nT("the app");
  /** What an app's tab says it is opening, for a subject read through an app. */
  const openingOf = (subject: Subject, person: string): Opening | null =>
    subject.publication_id
      ? { app: appName(subject.publication_id), person }
      : null;

  const busy = launcher.busy || saving;
  const shownError = error || launcher.error;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-6">
      {shownError ? <ErrorNote>{shownError}</ErrorNote> : null}
      <Section
        title={i18nT("Guests")}
        description={i18nT(
          "Everyone linked to a record in this project, opened in the published app as they see it. A guest who has not signed in yet is shown as their first sign-in will leave them, so you can check before sending their link.",
        )}
        actions={<Pill>{guests.length}</Pill>}
        flush
      >
        {guests.length === 0 ? (
          <p className="px-4 py-6 text-center text-xs text-muted-foreground">
            {i18nT(
              "No guests are linked to a record here yet. Link one under Admin, Guests.",
            )}
          </p>
        ) : (
          <>
            {apps.length === 0 ? (
              <p className="border-b px-4 py-2 text-xs text-muted-foreground">
                {i18nT(
                  "This project has no published app, so there is nothing to open as a guest.",
                )}
              </p>
            ) : null}
            <ul aria-label={i18nT("Guests")}>
              {guests.map((guest) => (
                <GuestRow
                  key={guest.id}
                  guest={guest}
                  apps={apps}
                  editable={editable}
                  busy={busy}
                  onOpen={(publicationId) =>
                    void launcher.launch(
                      {
                        subject: {
                          ...emptySubject("guest"),
                          subject_id: guest.id,
                          publication_id: publicationId,
                        },
                      },
                      { app: appName(publicationId), person: guest.name },
                    )
                  }
                />
              ))}
            </ul>
          </>
        )}
      </Section>
      <Section
        title={i18nT("Personas")}
        description={i18nT(
          "People to see this project as, saved so anyone administering access can switch between them. Viewing is read only and every request is recorded.",
        )}
        actions={
          <>
            <Pill>{personas.length}</Pill>
            {editable ? (
              <Button
                size="sm"
                variant="outline"
                disabled={busy || personas.length >= limit}
                onClick={() => setDraft(newDraft())}
              >
                {i18nT("New persona")}
              </Button>
            ) : null}
          </>
        }
        flush
      >
        {personas.length === 0 ? (
          <p className="px-4 py-6 text-center text-xs text-muted-foreground">
            {i18nT(
              "No personas yet. Add the people you check most, such as a coach, an athlete or a parent.",
            )}
          </p>
        ) : (
          <ul aria-label={i18nT("Personas")}>
            {personas.map((persona) => (
              <PersonaRow
                key={persona.id}
                persona={persona}
                editable={editable}
                chosen={chosen.includes(persona.id)}
                busy={busy}
                onChoose={(on) =>
                  setChosen((current) =>
                    on
                      ? [...current, persona.id].slice(-compareLimit)
                      : current.filter((id) => id !== persona.id),
                  )
                }
                onView={() =>
                  void launcher.launch(
                    { persona_id: persona.id },
                    openingOf(persona.subject, persona.name),
                  )
                }
                onEdit={() =>
                  setDraft({
                    id: persona.id,
                    name: persona.name,
                    subject: persona.subject,
                    linked: persona.linked_records,
                  })
                }
                onDelete={() => void remove(persona)}
              />
            ))}
          </ul>
        )}
        {check && personas.length > 0 ? (
          <div className="flex flex-col gap-2 border-t px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <Button
                size="sm"
                variant="outline"
                disabled={chosen.length === 0}
                onClick={() =>
                  setCompared(personas.filter((p) => chosen.includes(p.id)))
                }
              >
                {i18nT("Compare side by side")}
              </Button>
              <span className="text-xs text-muted-foreground">
                {i18nT(
                  "Choose up to {count} personas to count what each can open.",
                  { count: compareLimit },
                )}
              </span>
            </div>
            <PersonaCompare context={context} personas={compared} />
          </div>
        ) : null}
      </Section>

      <Dialog
        open={editable && draft !== null}
        onOpenChange={(open) => {
          if (!open && !saving) setDraft(null);
        }}
      >
        {draft ? (
          <DialogContent
            className="max-h-[90vh] overflow-y-auto sm:max-w-xl"
            data-testid="persona-dialog"
          >
            <DialogHeader>
              <DialogTitle>
                {draft.id ? i18nT("Edit persona") : i18nT("New persona")}
              </DialogTitle>
              <DialogDescription>
                {i18nT(
                  "Someone new is shown exactly as the rules would treat them, through the same row security, and nothing is granted to anyone.",
                )}
              </DialogDescription>
            </DialogHeader>
            {shownError ? <ErrorNote>{shownError}</ErrorNote> : null}
            <div className="flex min-w-0 flex-col gap-3">
              <Field label={i18nT("Name")}>
                <input
                  className={fieldClass}
                  value={draft.name}
                  maxLength={120}
                  placeholder={i18nT("Such as Parent of a sophomore")}
                  onChange={(event) =>
                    setDraft({ ...draft, name: event.target.value })
                  }
                />
              </Field>
              <SubjectEditor
                context={context}
                options={options}
                apps={apps}
                guests={guests}
                subject={draft.subject}
                linked={draft.linked}
                onChange={(subject, linked) =>
                  setDraft({ ...draft, subject, linked })
                }
              />
            </div>
            <DialogFooter>
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={() => setDraft(null)}
              >
                {i18nT("Cancel")}
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() =>
                  void launcher.launch(
                    { subject: draft.subject },
                    openingOf(
                      draft.subject,
                      draft.name.trim() || i18nT("this persona"),
                    ),
                  )
                }
              >
                {i18nT("View as without saving")}
              </Button>
              <Button
                size="sm"
                onClick={() => void save()}
                disabled={busy || !draft.name.trim()}
              >
                {i18nT("Save persona")}
              </Button>
            </DialogFooter>
          </DialogContent>
        ) : null}
      </Dialog>

      <Section
        title={i18nT("Sessions")}
        description={i18nT(
          "Every time someone viewed this project as another person, and each request they made.",
        )}
      >
        <div className="p-2">
          <ViewSessions context={context} sessions={sessions} />
        </div>
      </Section>
    </div>
  );
}
