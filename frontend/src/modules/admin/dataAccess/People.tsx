import { defineSourceText as i18nT } from "@/lib/i18n";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  accessRequest,
  messageOf,
  type AccessContext,
  type AccessKey,
  type Dimension,
  type KeyRecord,
  type Named,
  type Options,
} from "./api";
import { PersonDirectAccess } from "./PersonDirectAccess";
import { PersonFacts } from "./PersonFacts";
import { PersonLinks, type PersonLink } from "./PersonLinks";
import { EmptyState } from "@/components/ui/empty-state";
import { fieldClass } from "@/components/ui/field";
import { ListPane, ListPaneItem } from "@/components/ui/list-pane";
import { Detail, PageHeader, Pane } from "@/components/ui/page-header";
import { Pill } from "@/components/ui/pill";
import { ErrorNote, Section } from "@/components/ui/section";

interface Person {
  direct_configuration: {
    key_ids: string[];
    dimension_ids: string[];
    clearance_ids: string[];
    enabled: boolean;
    pending: boolean;
  };
  principal: { kind: string; id: string; name: string; email: string };
  roles: Named[];
  groups: Named[];
  links: PersonLink[];
  claims: Record<string, Record<string, unknown>>;
  grants: {
    source_kind: string;
    source_id: string;
    target_id: string;
    whole_dimension: boolean;
    name: string;
    dimension_kind: string;
    dimension: string;
    rule_name: string;
    direct: boolean;
    record?: KeyRecord;
  }[];
}
type Grant = Person["grants"][number];

const kindLabel = (kind: string) =>
  kind === "guest"
    ? i18nT("Guest")
    : kind === "service_account"
      ? i18nT("Service account")
      : i18nT("Person");

function sourceOf(grant: Grant) {
  if (grant.rule_name) return i18nT("Rule: {name}", { name: grant.rule_name });
  if (grant.direct) return i18nT("Given directly");
  const labels: Record<string, string> = {
    role: i18nT("Through a role"),
    group: i18nT("Through a group"),
    claim: i18nT("From a verified sign-in fact"),
    linked_entity: i18nT("Through a linked record"),
  };
  return labels[grant.source_kind] ?? grant.source_kind;
}

/** Grants grouped by the dimension that holds them. */
function GrantGroups({ grants, empty }: { grants: Grant[]; empty: string }) {
  if (grants.length === 0)
    return (
      <p className="px-4 py-6 text-center text-xs text-muted-foreground">
        {empty}
      </p>
    );
  const groups = new Map<string, Grant[]>();
  for (const grant of grants)
    groups.set(grant.dimension, [
      ...(groups.get(grant.dimension) ?? []),
      grant,
    ]);
  return (
    <div className="max-h-96 overflow-y-auto">
      {[...groups.entries()].map(([dimension, items]) => (
        <div key={dimension} className="border-t px-4 py-3 first:border-t-0">
          <p className="mb-1.5 text-xs font-medium text-muted-foreground">
            {dimension}
          </p>
          <ul className="grid gap-2">
            {items.map((grant, index) => (
              <li key={index}>
                <p className="text-meta">
                  {grant.whole_dimension
                    ? i18nT("All {name}", { name: grant.name })
                    : grant.name}
                </p>
                <p className="text-xs text-muted-foreground">
                  {sourceOf(grant)}
                </p>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}

export function AccessPeople({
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
  const [kind, setKind] = useState("user");
  const recipients =
    options[
      kind === "guest"
        ? "guests"
        : kind === "service_account"
          ? "service_accounts"
          : "users"
    ];
  const [filter, setFilter] = useState("");
  const [selected, setSelected] = useState(options.users[0]?.id ?? "");
  const selection = useRef({ kind, selected });
  useEffect(() => {
    selection.current = { kind, selected };
  }, [kind, selected]);
  const [person, setPerson] = useState<Person | null>(null);
  const [dimensions, setDimensions] = useState<Dimension[]>([]);
  const [keys, setKeys] = useState<AccessKey[]>([]);
  const [direct, setDirect] = useState<string[]>([]);
  const [whole, setWhole] = useState<string[]>([]);
  const [clearances, setClearances] = useState<string[]>([]);
  const [links, setLinks] = useState<Person["links"]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [linking, setLinking] = useState(false);
  const load = useCallback(
    async (updateDraft = true) => {
      if (!selected) return;
      const data = await accessRequest<Person>(
        context,
        `/people/${kind}/${selected}`,
      );
      if (
        selection.current.kind !== kind ||
        selection.current.selected !== selected
      )
        return;
      setPerson(data);
      if (updateDraft) {
        setLinks(data.links);
        setDirect(data.direct_configuration.key_ids);
        setWhole(data.direct_configuration.dimension_ids);
        setClearances(data.direct_configuration.clearance_ids);
      }
    },
    [context, kind, selected],
  );
  useEffect(() => {
    setPerson(null);
    setError("");
    void load().catch((e) => setError(messageOf(e)));
  }, [load]);
  useEffect(() => {
    if (!person?.direct_configuration.pending) return;
    const timer = setTimeout(
      () => void load(false).catch((e) => setError(messageOf(e))),
      1500,
    );
    return () => clearTimeout(timer);
  }, [person, load]);
  useEffect(() => {
    let live = true;
    void (async () => {
      const data = await accessRequest<{ dimensions: Dimension[] }>(
        context,
        "/dimensions",
      );
      const all: AccessKey[] = [];
      for (const dimension of data.dimensions) {
        let offset = 0;
        while (true) {
          const page = await accessRequest<{
            keys: AccessKey[];
            total: number;
          }>(
            context,
            `/dimensions/${dimension.id}/keys?limit=200&offset=${offset}`,
          );
          all.push(
            ...page.keys.map((key) => ({ ...key, dimension_id: dimension.id })),
          );
          offset += page.keys.length;
          if (offset >= page.total || page.keys.length === 0) break;
        }
      }
      if (live) {
        setDimensions(data.dimensions);
        setKeys(all);
      }
    })().catch((e) => {
      if (live) setError(messageOf(e));
    });
    return () => {
      live = false;
    };
  }, [context]);
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await accessRequest(
        context,
        `/people/${kind}/${selected}/direct`,
        "PUT",
        { key_ids: direct, dimension_ids: whole, clearance_ids: clearances },
      );
      await load();
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const saveLinks = async () => {
    setBusy(true);
    setError("");
    try {
      await accessRequest(context, `/people/${kind}/${selected}/links`, "PUT", {
        entity_ids: links.map((link) => link.entity_id),
      });
      await load();
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  const recipientLabel =
    kind === "guest"
      ? i18nT("Guests")
      : kind === "service_account"
        ? i18nT("Service accounts")
        : i18nT("People");
  const keyGrants = person?.grants.filter(
    (grant) => grant.dimension_kind !== "marking",
  );
  const clearanceGrants = person?.grants.filter(
    (grant) => grant.dimension_kind === "marking",
  );
  const memberships = person ? [...person.roles, ...person.groups] : [];
  return (
    <Pane>
      <ListPane label={recipientLabel} query={filter} onQuery={setFilter}>
        <select
          className={`${fieldClass} mb-2 h-7 text-xs`}
          aria-label={i18nT("Recipient type")}
          value={kind}
          disabled={busy}
          onChange={(event) => {
            setKind(event.target.value);
            setSelected("");
            setPerson(null);
          }}
        >
          <option value="user">{i18nT("People")}</option>
          <option value="guest">{i18nT("Guests")}</option>
          <option value="service_account">{i18nT("Service accounts")}</option>
        </select>
        {recipients
          .filter((user) =>
            user.name.toLowerCase().includes(filter.toLowerCase()),
          )
          .map((user) => (
            <ListPaneItem
              key={user.id}
              selected={selected === user.id}
              onSelect={() => {
                if (busy) return;
                setSelected(user.id);
                setLinking(false);
              }}
              title={user.name}
            />
          ))}
      </ListPane>
      <Detail>
        <ErrorNote>{error}</ErrorNote>
        {!person && !error && !selected && (
          <EmptyState
            title={i18nT("Choose someone")}
            description={i18nT(
              "Pick a person from the list to see what they can access and why.",
            )}
          />
        )}
        {person && (
          <>
            <PageHeader
              title={person.principal.name}
              meta={
                <>
                  <Pill tone="accent">{kindLabel(person.principal.kind)}</Pill>
                  {person.principal.email && (
                    <span className="text-xs text-muted-foreground">
                      {person.principal.email}
                    </span>
                  )}
                  {person.direct_configuration.pending && (
                    <span role="status">
                      <Pill tone="warn">{i18nT("Updating access…")}</Pill>
                    </span>
                  )}
                </>
              }
            />
            <Section
              title={i18nT("Roles")}
              description={i18nT("Roles and groups this person belongs to.")}
            >
              {memberships.length === 0 ? (
                <p className="text-xs text-muted-foreground">
                  {i18nT("No roles or groups")}
                </p>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {person.roles.map((role) => (
                    <Pill key={`role:${role.id}`} tone="accent">
                      {role.name}
                    </Pill>
                  ))}
                  {person.groups.map((group) => (
                    <Pill key={`group:${group.id}`}>{group.name}</Pill>
                  ))}
                </div>
              )}
            </Section>
            <Section
              flush
              title={i18nT("Keys they hold")}
              description={i18nT(
                "Each key is shown with the rule or grant that gave it.",
              )}
              actions={<Pill>{keyGrants?.length ?? 0}</Pill>}
            >
              <GrantGroups grants={keyGrants ?? []} empty={i18nT("No keys.")} />
            </Section>
            <Section
              flush
              title={i18nT("Clearances")}
              description={i18nT(
                "Sensitivity labels this person is cleared to see.",
              )}
              actions={<Pill>{clearanceGrants?.length ?? 0}</Pill>}
            >
              <GrantGroups
                grants={clearanceGrants ?? []}
                empty={i18nT("No clearances.")}
              />
            </Section>
            <PersonDirectAccess
              dimensions={dimensions}
              keys={keys}
              direct={direct}
              whole={whole}
              clearances={clearances}
              editable={editable}
              busy={busy}
              onDirect={setDirect}
              onWhole={setWhole}
              onClearances={setClearances}
              onSave={() => void save()}
            />
            <PersonLinks
              context={context}
              options={options}
              principalId={selected}
              principalKind={kind}
              links={links}
              editable={editable}
              check={check}
              busy={busy}
              linking={linking}
              onToggleLinking={() => setLinking((value) => !value)}
              onLinks={setLinks}
              onSave={() => void saveLinks()}
            />
            <PersonFacts claims={person.claims} />
          </>
        )}
      </Detail>
    </Pane>
  );
}
