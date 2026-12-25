import { useCallback, useEffect, useState } from "react";
import { IconCircleCheck } from "@tabler/icons-react";
import { apiFetch } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import type { ConnectionSetupItem } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { CopyableCode } from "@/modules/admin/adminUxControls";

/** Provider-side setup left on a saved connection: each step says what it is
 *  for, offers to do it through the provider's API, and otherwise shows the
 *  exact value to paste and where. */
export function ConnectionFinishSetup({ connectorId }: { connectorId: string }) {
  const { t: i18nT } = useI18n();
  const [items, setItems] = useState<ConnectionSetupItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const url = `/connectors/${encodeURIComponent(connectorId)}/setup`;
  const load = useCallback(async () => {
    try {
      setItems((await apiFetch<{ items: ConnectionSetupItem[] }>(url)).items);
      setError(null);
    } catch (failure) {
      setError(extractErrorMessage(failure, i18nT("Could not check the remaining setup.")));
    }
  }, [url, i18nT]);
  useEffect(() => {
    void load();
  }, [load]);

  async function apply(key: string, value?: string): Promise<boolean> {
    setBusy(key);
    try {
      const result = await apiFetch<{ items: ConnectionSetupItem[] }>(url, {
        method: "POST",
        body: JSON.stringify({ key, value }),
      });
      setItems(result.items);
      setError(null);
      return true;
    } catch (failure) {
      setError(extractErrorMessage(failure, i18nT("Lodge could not finish this step.")));
      return false;
    } finally {
      setBusy(null);
    }
  }

  if (error && items === null)
    return (
      <p role="alert" className="text-sm text-destructive">
        {error}
      </p>
    );
  if (items === null)
    return (
      <div className="space-y-2" aria-busy>
        <div className="h-4 w-1/2 animate-pulse rounded bg-muted" />
        <div className="h-16 animate-pulse rounded bg-muted" />
      </div>
    );
  if (items.length === 0)
    return <p className="text-sm">{i18nT("Nothing else to set up.")}</p>;
  return (
    <div className="min-w-0 space-y-3 text-sm [overflow-wrap:anywhere]">
      {items.map((item) => (
        <section key={item.key} className="space-y-2 rounded border border-border p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="font-medium">{item.label}</h3>
            {item.status === "done" ? (
              <span className="inline-flex items-center gap-1 text-xs text-emerald-700 dark:text-emerald-400">
                <IconCircleCheck className="h-4 w-4" aria-hidden />
                {i18nT("Done")}
              </span>
            ) : item.status === "unavailable" ? (
              <span className="text-xs text-muted-foreground">{i18nT("Not available")}</span>
            ) : (
              <span className="text-xs text-amber-700 dark:text-amber-400">{i18nT("To do")}</span>
            )}
          </div>
          <p className="text-muted-foreground">{item.instructions}</p>
          {item.status === "todo" && item.can_apply ? (
            <Button size="sm" disabled={busy !== null} onClick={() => void apply(item.key)}>
              {busy === item.key ? i18nT("Setting it up…") : i18nT("Set it up for me")}
            </Button>
          ) : null}
          {item.input && item.status !== "unavailable" ? (
            <PastedValueField
              item={item}
              input={item.input}
              busy={busy !== null}
              saving={busy === item.key}
              onSave={(value) => apply(item.key, value)}
            />
          ) : null}
          {item.value && item.status !== "unavailable" ? (
            <CopyableCode className="max-w-full" value={item.value} label={item.label} />
          ) : null}
          {item.problem ? <p className="text-xs text-destructive">{item.problem}</p> : null}
        </section>
      ))}
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
    </div>
  );
}

/** A value only the provider can show, such as a key it displays once. Kept in
 *  memory until saved, and cleared once Lodge has stored it. */
export function PastedValueField({
  item,
  input,
  busy,
  saving,
  onSave,
}: {
  item: ConnectionSetupItem;
  input: NonNullable<ConnectionSetupItem["input"]>;
  busy: boolean;
  saving: boolean;
  onSave: (value: string) => Promise<boolean>;
}) {
  const { t: i18nT } = useI18n();
  const [pasted, setPasted] = useState("");
  return (
    <form
      className="flex flex-wrap items-center gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        void onSave(pasted.trim()).then((saved) => saved && setPasted(""));
      }}
    >
      <Input
        type={input.secret ? "password" : "text"}
        autoComplete="off"
        spellCheck={false}
        aria-label={item.label}
        placeholder={input.placeholder}
        value={pasted}
        onChange={(event) => setPasted(event.target.value)}
        className="min-w-0 flex-1"
      />
      <Button type="submit" size="sm" disabled={busy || pasted.trim() === ""}>
        {saving ? i18nT("Saving…") : i18nT("Save")}
      </Button>
    </form>
  );
}

/** The Finish setup window, opened after connecting and from the Connections page. */
export function FinishSetupDialog({
  connectorId,
  name,
  intro,
  onClose,
}: {
  connectorId: string;
  name: string;
  intro?: string;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
        <DialogTitle>{i18nT("Finish setting up {value0}", { value0: name })}</DialogTitle>
        {intro ? <p className="text-sm text-muted-foreground">{intro}</p> : null}
        <ConnectionFinishSetup connectorId={connectorId} />
        <div className="flex justify-end">
          <Button onClick={onClose}>{i18nT("Done")}</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
