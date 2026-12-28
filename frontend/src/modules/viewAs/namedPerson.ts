import { accessRequest, type AccessContext } from "@/modules/admin/dataAccess/api";

import { listSessions } from "./api";

export interface NamedPerson {
  kind: "user" | "guest";
  id: string;
  name: string;
  /** What tells two people with the same name apart. */
  detail: string;
}

/** The app ``workspaceId`` is published as, when it is. */
export interface PublishedApp {
  id: string;
  name: string;
}

const ID = /^(user|guest):([0-9a-f-]{36})$/i;
const same = (a: string, b: string) =>
  a.trim().toLocaleLowerCase() === b.trim().toLocaleLowerCase();

/** The people ``named`` may mean, and the published app they would open.
 *
 * An exact name or email wins over a part of one, so "Ana" is not also every
 * "Anastasia". An id names one person outright. */
export async function findNamedPerson(
  context: AccessContext,
  named: string,
  workspaceId: string,
): Promise<{ people: NamedPerson[]; published: PublishedApp | null }> {
  const id = named.trim().match(ID);
  const [found, listed] = await Promise.all([
    id
      ? null
      : accessRequest<{
          people: { id: string; name: string; email: string }[];
        }>(context, `/people?limit=200&q=${encodeURIComponent(named.trim())}`),
    listSessions(context),
  ]);
  const published =
    listed.apps.find((app) => app.workspace_id === workspaceId) ?? null;
  if (id) {
    const kind = id[1].toLowerCase() as NamedPerson["kind"];
    const guest = listed.guests.find((item) => item.id === id[2]);
    return {
      people: [{ kind, id: id[2], name: guest?.name ?? "", detail: "" }],
      published,
    };
  }
  const wanted = named.trim().toLocaleLowerCase();
  const people: NamedPerson[] = [
    ...(found?.people ?? []).map((person) => ({
      kind: "user" as const,
      id: person.id,
      name: person.name || person.email,
      detail: person.email,
    })),
    ...listed.guests
      .filter((guest) => guest.name.toLocaleLowerCase().includes(wanted))
      .map((guest) => ({
        kind: "guest" as const,
        id: guest.id,
        name: guest.name,
        detail: guest.records.join(", "),
      })),
  ];
  const exact = people.filter(
    (person) => same(person.name, named) || same(person.detail, named),
  );
  return { people: exact.length > 0 ? exact : people, published };
}
