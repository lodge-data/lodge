import { useEffect, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import {
  searchRecipients,
  recipientKey,
  type Recipient,
  type RecipientKind,
} from "./assetSharingApi";

export function SharingRecipientPicker({
  base,
  recipients,
  disabled,
  external,
  onPick,
}: {
  base: string;
  recipients: Recipient[];
  disabled: boolean;
  external: boolean;
  onPick: (recipient: Recipient) => void;
}) {
  const { t } = useI18n();
  const id = useId();
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<RecipientKind | null>(null);
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<{
    options: Recipient[];
    total: number;
    has_more?: boolean;
  }>({ options: [], total: 0 });
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [active, setActive] = useState(-1);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!open) return;
    let live = true;
    setLoading(true);
    setError("");
    const timer = setTimeout(() => {
      void searchRecipients(base, kind, query, offset)
        .then((next) => {
          if (live) {
            setPage(next);
            setActive(-1);
            setLoading(false);
          }
        })
        .catch((cause) => {
          if (live) {
            setError(
              cause instanceof Error
                ? cause.message
                : t("Unable to search people and groups"),
            );
            setLoading(false);
          }
        });
    }, 200);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [base, kind, query, offset, open, revision, t]);
  const names = {
    user: t("Person"),
    group: t("Group"),
    role: t("Role"),
    guest: t("Guest"),
    service_account: t("Service account"),
  };
  const existing = new Set(recipients.map(recipientKey));
  const matches = page.options.filter(
    (option) => !existing.has(recipientKey(option)),
  );
  const choose = (option: Recipient) => {
    onPick(option);
    setQuery("");
    setOffset(0);
    setActive(-1);
    setOpen(false);
  };
  const reset = () => {
    setPage({ options: [], total: 0 });
    setOffset(0);
    setActive(-1);
  };
  return (
    <div className="space-y-2">
      <div
        className="relative"
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null))
            setOpen(false);
        }}
      >
        <Input
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={open}
          aria-controls={id}
          aria-activedescendant={active >= 0 ? `${id}-${active}` : undefined}
          aria-label={t("Add people or groups")}
          placeholder={t("Add people or groups")}
          value={query}
          disabled={disabled}
          autoComplete="off"
          onFocus={() => setOpen(true)}
          onChange={(event) => {
            setQuery(event.target.value);
            reset();
            setOpen(true);
          }}
          onKeyDown={(event) => {
            if (event.key === "Escape" && open) {
              event.preventDefault();
              event.stopPropagation();
              setOpen(false);
            }
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
              event.preventDefault();
              setOpen(true);
              if (matches.length)
                setActive((index) =>
                  event.key === "ArrowDown"
                    ? (index + 1) % matches.length
                    : (index <= 0 ? matches.length : index) - 1,
                );
            }
            if (event.key === "Enter" && open && matches[active]) {
              event.preventDefault();
              choose(matches[active]);
            }
          }}
        />
        {open && (
          <div className="absolute inset-x-0 top-full z-50 mt-1 rounded-md border bg-popover shadow-md">
            <div
              id={id}
              role="listbox"
              aria-label={t("People and groups")}
              className="max-h-52 overflow-y-auto py-1"
            >
              {!loading &&
                !error &&
                matches.map((option, index) => (
                  <button
                    key={recipientKey(option)}
                    id={`${id}-${index}`}
                    type="button"
                    role="option"
                    aria-selected={active === index}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => choose(option)}
                    className={`flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-sm hover:bg-accent ${active === index ? "bg-accent" : ""}`}
                  >
                    <span className="min-w-0 truncate">{option.label}</span>
                    <span className="shrink-0 text-xs text-muted-foreground">
                      {names[option.principal_kind]}
                    </span>
                  </button>
                ))}
              {loading && (
                <p role="status" className="p-3 text-xs">
                  {t("Searching…")}
                </p>
              )}
              {!loading && !error && !matches.length && (
                <p className="p-3 text-xs text-muted-foreground">
                  {t("No matching people or groups")}
                </p>
              )}
              {error && (
                <div role="alert" className="p-3 text-xs text-destructive">
                  {error}
                  <button
                    className="ml-2 underline"
                    onClick={() => setRevision((value) => value + 1)}
                  >
                    {t("Retry")}
                  </button>
                </div>
              )}
            </div>
            {page.total > page.options.length && (
              <div className="flex justify-end gap-2 border-t p-1">
                <Button
                  size="xs"
                  variant="ghost"
                  disabled={offset === 0 || loading}
                  onClick={() => {
                    setOffset(offset - 50);
                    setActive(-1);
                  }}
                >
                  {t("Previous")}
                </Button>
                <Button
                  size="xs"
                  variant="ghost"
                  disabled={
                    loading || !(page.has_more ?? offset + 50 < page.total)
                  }
                  onClick={() => {
                    setOffset(offset + 50);
                    setActive(-1);
                  }}
                >
                  {t("Next")}
                </Button>
              </div>
            )}
          </div>
        )}
      </div>
      <details className="text-xs text-muted-foreground">
        <summary className="cursor-pointer">
          {t("Other recipient types")}
        </summary>
        <select
          aria-label={t("Recipient type")}
          value={kind ?? ""}
          disabled={disabled}
          className="mt-2 h-8 w-full rounded border bg-background px-2"
          onChange={(event) => {
            setKind((event.target.value || null) as RecipientKind | null);
            reset();
          }}
        >
          <option value="">{t("People and groups")}</option>
          <option value="role">{t("Project roles")}</option>
          {external && (
            <>
              <option value="guest">{t("Guests")}</option>
              <option value="service_account">{t("Service accounts")}</option>
            </>
          )}
        </select>
      </details>
    </div>
  );
}
