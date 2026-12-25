import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Field, fieldClass } from "@/components/ui/field";
import { RowRemoveAction } from "@/components/ui/row-actions";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { AccessCheck } from "@/modules/admin/dataAccess/Check";
import type { AccessContext, Options } from "@/modules/admin/dataAccess/api";
import {
  emptySubject,
  type LinkedGuest,
  type Subject,
  type SubjectKind,
} from "./api";

export interface LinkedRecord {
  id: string;
  name: string;
}

const KINDS: [SubjectKind, string][] = [
  ["user", i18nT("A person in this organization")],
  ["guest", i18nT("A guest of a published app")],
  ["hypothetical_member", i18nT("Someone new, given a role")],
  ["hypothetical_guest", i18nT("A new viewer of a published app")],
];

function ClaimRows({
  claims,
  onChange,
}: {
  claims: Subject["claims"];
  onChange: (next: Subject["claims"]) => void;
}) {
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const entries = Object.entries(claims);
  const add = () => {
    const key = name.trim();
    if (!key) return;
    onChange({ ...claims, [key]: value.trim() });
    setName("");
    setValue("");
  };
  return (
    <div className="flex min-w-0 flex-col gap-1">
      {entries.map(([key, current]) => (
        <div key={key} className="flex items-center gap-2 text-sm">
          <span className="min-w-0 break-words font-medium">{key}</span>
          <span className="min-w-0 flex-1 break-words text-muted-foreground">
            {String(current)}
          </span>
          <RowRemoveAction
            label={i18nT("Remove {name}", { name: key })}
            onClick={() =>
              onChange(
                Object.fromEntries(entries.filter(([other]) => other !== key)),
              )
            }
          />
        </div>
      ))}
      <div className="flex flex-wrap items-end gap-2">
        <input
          aria-label={i18nT("Claim name")}
          placeholder={i18nT("Claim, such as team")}
          className={`${fieldClass} w-40`}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <input
          aria-label={i18nT("Claim value")}
          placeholder={i18nT("Value")}
          className={`${fieldClass} w-40`}
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
        <Button
          size="sm"
          variant="outline"
          onClick={add}
          disabled={!name.trim()}
        >
          {i18nT("Add claim")}
        </Button>
      </div>
    </div>
  );
}

/** Signed-in guests, then linked guests who have not signed in yet, each once. */
function guestChoices(
  options: Options,
  guests: LinkedGuest[],
): { id: string; name: string }[] {
  const listed = new Set(options.guests.map((guest) => guest.id));
  return [
    ...options.guests,
    ...guests
      .filter((guest) => guest.status === "invited" && !listed.has(guest.id))
      .map((guest) => ({
        id: guest.id,
        name: i18nT("{name} (not signed in yet)", { name: guest.name }),
      })),
  ];
}

/** Who to view the project as: a real person or guest, or someone hypothetical. */
export function SubjectEditor({
  context,
  options,
  apps,
  guests,
  subject,
  linked,
  onChange,
}: {
  context: AccessContext;
  options: Options;
  apps: { id: string; name: string }[];
  /** Guests linked to this project's records, including those not signed in yet. */
  guests: LinkedGuest[];
  subject: Subject;
  linked: LinkedRecord[];
  onChange: (subject: Subject, linked: LinkedRecord[]) => void;
}) {
  const [picking, setPicking] = useState(false);
  const hypothetical =
    subject.kind === "hypothetical_member" ||
    subject.kind === "hypothetical_guest";
  const throughApp =
    subject.kind === "guest" || subject.kind === "hypothetical_guest";
  const set = (patch: Partial<Subject>) =>
    onChange({ ...subject, ...patch }, linked);
  const people =
    subject.kind === "guest" ? guestChoices(options, guests) : options.users;

  return (
    <div className="flex min-w-0 flex-col gap-3">
      <Field label={i18nT("Who")}>
        <select
          className={fieldClass}
          value={subject.kind}
          onChange={(event) =>
            onChange(emptySubject(event.target.value as SubjectKind), [])
          }
        >
          {KINDS.map(([kind, label]) => (
            <option key={kind} value={kind}>
              {label}
            </option>
          ))}
        </select>
      </Field>
      {!hypothetical ? (
        <Field
          label={subject.kind === "guest" ? i18nT("Guest") : i18nT("Person")}
        >
          <select
            className={fieldClass}
            value={subject.subject_id ?? ""}
            onChange={(event) =>
              set({ subject_id: event.target.value || null })
            }
          >
            <option value="">{i18nT("Choose")}</option>
            {people.map((person) => (
              <option key={person.id} value={person.id}>
                {person.name}
              </option>
            ))}
          </select>
        </Field>
      ) : null}
      {subject.kind === "hypothetical_member" ? (
        <>
          <Field label={i18nT("Role in this project")}>
            <select
              className={fieldClass}
              value={subject.role_id ?? ""}
              onChange={(event) => set({ role_id: event.target.value || null })}
            >
              <option value="">{i18nT("Choose a role")}</option>
              {options.roles.map((role) => (
                <option key={role.id} value={role.id}>
                  {role.name}
                </option>
              ))}
            </select>
          </Field>
          {options.groups.length > 0 ? (
            <fieldset className="flex min-w-0 flex-col gap-1">
              <legend className="text-label text-muted-foreground">
                {i18nT("Groups")}
              </legend>
              <div className="flex flex-wrap gap-x-4 gap-y-1">
                {options.groups.map((group) => (
                  <label
                    key={group.id}
                    className="flex items-center gap-1.5 text-sm"
                  >
                    <input
                      type="checkbox"
                      checked={subject.group_ids.includes(group.id)}
                      onChange={(event) =>
                        set({
                          group_ids: event.target.checked
                            ? [...subject.group_ids, group.id]
                            : subject.group_ids.filter((id) => id !== group.id),
                        })
                      }
                    />
                    {group.name}
                  </label>
                ))}
              </div>
            </fieldset>
          ) : null}
        </>
      ) : null}
      {throughApp || subject.publication_id ? (
        <Field
          label={i18nT("Published app")}
          help={
            throughApp
              ? undefined
              : i18nT("Leave empty to view the project itself.")
          }
        >
          <select
            className={fieldClass}
            value={subject.publication_id ?? ""}
            onChange={(event) =>
              set({ publication_id: event.target.value || null })
            }
          >
            <option value="">
              {throughApp ? i18nT("Choose an app") : i18nT("No app")}
            </option>
            {apps.map((app) => (
              <option key={app.id} value={app.id}>
                {app.name}
              </option>
            ))}
          </select>
        </Field>
      ) : apps.length > 0 ? (
        <Button
          size="xs"
          variant="ghost"
          className="self-start"
          onClick={() => set({ publication_id: apps[0].id })}
        >
          {i18nT("View through a published app")}
        </Button>
      ) : null}
      {hypothetical ? (
        <>
          <div className="flex min-w-0 flex-col gap-1">
            <span className="text-label text-muted-foreground">
              {i18nT("Linked records")}
            </span>
            {linked.map((record) => (
              <div key={record.id} className="flex items-center gap-2 text-sm">
                <span className="min-w-0 flex-1 break-words">
                  {record.name}
                </span>
                <RowRemoveAction
                  label={i18nT("Remove {name}", { name: record.name })}
                  onClick={() => {
                    const next = linked.filter((item) => item.id !== record.id);
                    onChange(
                      { ...subject, entity_ids: next.map((item) => item.id) },
                      next,
                    );
                  }}
                />
              </div>
            ))}
            {picking ? (
              <div className="rounded border bg-surface-sunken px-3 py-2">
                <AccessCheck
                  context={context}
                  options={options}
                  linkTarget
                  onPick={(record) => {
                    const next = linked.some((item) => item.id === record.id)
                      ? linked
                      : [...linked, { id: record.id, name: record.name }];
                    onChange(
                      { ...subject, entity_ids: next.map((item) => item.id) },
                      next,
                    );
                    setPicking(false);
                  }}
                />
              </div>
            ) : (
              <Button
                size="xs"
                variant="ghost"
                className="self-start"
                onClick={() => setPicking(true)}
              >
                {i18nT("Link a record")}
              </Button>
            )}
          </div>
          <div className="flex min-w-0 flex-col gap-1">
            <span className="text-label text-muted-foreground">
              {i18nT("Verified claims")}
            </span>
            <ClaimRows
              claims={subject.claims}
              onChange={(claims) => set({ claims })}
            />
          </div>
        </>
      ) : null}
    </div>
  );
}
