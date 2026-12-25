import { useEffect, useState } from "react";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { accessRequest, messageOf, type AccessContext } from "../api";
import { PageControls } from "./PageControls";
import { keyPath, type HolderKind, type Principal } from "./api";
import { fieldClass } from "@/components/ui/field";
import { ErrorNote } from "@/components/ui/section";

export interface PrincipalChoice extends Principal {
  kind: HolderKind;
}
export function PrincipalPicker({
  context,
  keyId,
  value,
  onChange,
}: {
  context: AccessContext;
  keyId: string;
  value: PrincipalChoice | null;
  onChange: (value: PrincipalChoice | null) => void;
}) {
  const [kind, setKind] = useState<HolderKind>("user");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [items, setItems] = useState<Principal[]>([]);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    const timer = setTimeout(() => {
      const search = new URLSearchParams({
        holder_kind: kind,
        query,
        limit: "25",
        offset: String(offset),
      });
      void accessRequest<{ items: Principal[]; total: number }>(
        context,
        `${keyPath(keyId)}/principals?${search}`,
      )
        .then((page) => {
          if (live) {
            setItems(page.items);
            setTotal(page.total);
            setError("");
          }
        })
        .catch((e) => {
          if (live) {
            setItems([]);
            setTotal(0);
            setError(messageOf(e));
          }
        });
    }, 200);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [context, keyId, kind, query, offset]);
  return (
    <div className="@container min-w-0 space-y-1.5">
      <div className="grid gap-2 @lg:grid-cols-[7rem_minmax(0,1fr)_minmax(0,1.3fr)]">
        <select
          className={fieldClass}
          aria-label={i18nT("Recipient type")}
          value={kind}
          onChange={(e) => {
            setKind(e.target.value as HolderKind);
            setOffset(0);
            onChange(null);
          }}
        >
          <option value="user">{i18nT("People")}</option>
          <option value="group">{i18nT("Groups")}</option>
          <option value="role">{i18nT("Roles")}</option>
        </select>
        <input
          className={fieldClass}
          aria-label={i18nT("Find recipient")}
          placeholder={i18nT("Search by name or email")}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setOffset(0);
          }}
        />
        <select
          className={fieldClass}
          aria-label={i18nT("Recipient")}
          value={value?.kind === kind ? value.id : ""}
          onChange={(e) => {
            const item = items.find((person) => person.id === e.target.value);
            onChange(item ? { ...item, kind } : null);
          }}
        >
          <option value="">{i18nT("Choose a recipient")}</option>
          {value?.kind === kind &&
            !items.some((item) => item.id === value.id) && (
              <option value={value.id}>{value.name}</option>
            )}
          {items.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name || item.email}
              {item.email && item.name ? ` · ${item.email}` : ""}
            </option>
          ))}
        </select>
      </div>
      <ErrorNote>{error}</ErrorNote>
      <PageControls offset={offset} total={total} onChange={setOffset} />
    </div>
  );
}
