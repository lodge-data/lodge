import { defineSourceText as i18nT } from "@/lib/i18n";
import { useState } from "react";
import { IconPlus } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import {
  accessRequest,
  type AccessContext,
  type AccessKey,
  type Authority,
  type Options,
} from "./api";
import { dataTable } from "@/components/ui/data-list";
import { fieldClass } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { RowRemoveAction } from "@/components/ui/row-actions";
import { Section } from "@/components/ui/section";

export function AuthorityEditor({
  context,
  selected,
  keys,
  authorities,
  appoint,
  busy,
  options,
  act,
}: {
  context: AccessContext;
  selected: string;
  keys: AccessKey[];
  authorities: Authority[];
  appoint: boolean;
  busy: boolean;
  options: Options;
  act: (run: () => Promise<unknown>) => Promise<void>;
}) {
  const [holderKind, setHolderKind] = useState<"users" | "groups" | "roles">(
    "users",
  );
  const [holder, setHolder] = useState("");
  const [authorityKey, setAuthorityKey] = useState("");
  const [mayGrant, setMayGrant] = useState(true);
  const [mayAssign, setMayAssign] = useState(false);
  const [mayRemove, setMayRemove] = useState(false);
  const powers = (item: Authority) =>
    [
      item.may_grant && i18nT("Give to people"),
      item.may_assign && i18nT("Label records"),
      item.may_remove && i18nT("Remove labels"),
    ].filter(Boolean) as string[];
  return (
    <Section
      flush
      title={i18nT("Who manages this")}
      description={i18nT(
        "People, groups or roles that can give these keys to people, put them on records, or take them off.",
      )}
    >
      {authorities.length === 0 ? (
        <p className="px-4 py-6 text-center text-xs text-muted-foreground">
          {i18nT("Only admins manage this dimension.")}
        </p>
      ) : (
        <div className="max-h-72 overflow-y-auto">
          <table className={dataTable.root}>
            <thead className={dataTable.head}>
              <tr>
                <th className={dataTable.th}>{i18nT("Holder")}</th>
                <th className={dataTable.th}>{i18nT("Covers")}</th>
                <th className={dataTable.th}>{i18nT("Can")}</th>
                <th className={`${dataTable.th} w-10`}>
                  <span className="sr-only">{i18nT("Actions")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {authorities.map((item) => (
                <tr key={item.id} className={dataTable.row}>
                  <td className={`${dataTable.td} font-medium`}>
                    {item.holder_name}
                  </td>
                  <td className={`${dataTable.td} text-muted-foreground`}>
                    {item.key_id
                      ? (keys.find((k) => k.id === item.key_id)?.name ??
                        i18nT("Specific key"))
                      : i18nT("All keys")}
                  </td>
                  <td className={dataTable.td}>
                    <span className="flex flex-wrap gap-1">
                      {powers(item).map((power) => (
                        <Pill key={power}>{power}</Pill>
                      ))}
                    </span>
                  </td>
                  <td className={`${dataTable.td} text-right`}>
                    {appoint && (
                      <RowRemoveAction
                        label={i18nT("Remove {name}", {
                          name: item.holder_name,
                        })}
                        disabled={busy}
                        onClick={() =>
                          void act(() =>
                            accessRequest(
                              context,
                              `/authorities/${item.id}`,
                              "DELETE",
                            ),
                          )
                        }
                      />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {appoint && (
        <form
          className="grid gap-3 border-t bg-surface-sunken px-4 py-3 sm:grid-cols-[8rem_minmax(0,1fr)_minmax(0,1fr)]"
          onSubmit={(event) => {
            event.preventDefault();
            void act(() =>
              accessRequest(context, "/authorities", "PUT", {
                dimension_id: selected,
                key_id: authorityKey || null,
                holder_kind: {
                  users: "user",
                  groups: "group",
                  roles: "role",
                }[holderKind],
                holder_id: holder,
                may_grant: mayGrant,
                may_assign: mayAssign,
                may_remove: mayRemove,
              }),
            );
          }}
        >
          <select
            className={fieldClass}
            aria-label={i18nT("Authority holder type")}
            value={holderKind}
            onChange={(e) => {
              setHolderKind(e.target.value as typeof holderKind);
              setHolder("");
            }}
          >
            <option value="users">{i18nT("Person")}</option>
            <option value="groups">{i18nT("Group")}</option>
            <option value="roles">{i18nT("Role")}</option>
          </select>
          <select
            className={fieldClass}
            aria-label={i18nT("Authority holder")}
            value={holder}
            onChange={(e) => setHolder(e.target.value)}
            required
          >
            <option value="">
              {
                {
                  users: i18nT("Choose a person"),
                  groups: i18nT("Choose a group"),
                  roles: i18nT("Choose a role"),
                }[holderKind]
              }
            </option>
            {options[holderKind].map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
          <select
            className={fieldClass}
            aria-label={i18nT("Authority key")}
            value={authorityKey}
            onChange={(e) => setAuthorityKey(e.target.value)}
          >
            <option value="">{i18nT("All keys")}</option>
            {keys.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 sm:col-span-3">
            {(
              [
                [i18nT("Give to people"), mayGrant, setMayGrant],
                [i18nT("Label records"), mayAssign, setMayAssign],
                [i18nT("Remove labels"), mayRemove, setMayRemove],
              ] as const
            ).map(([label, checked, change]) => (
              <label key={label} className="flex items-center gap-1.5 text-xs">
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={(e) => change(e.target.checked)}
                />
                {label}
              </label>
            ))}
            <Button
              size="sm"
              variant="outline"
              className="ml-auto"
              disabled={busy || !holder}
            >
              <IconPlus size={13} />
              {i18nT("Add manager")}
            </Button>
          </div>
        </form>
      )}
    </Section>
  );
}
