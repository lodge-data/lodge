import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import { NOTIFICATIONS_REFRESH_EVENT } from "./events";
import {
  listNotificationEventTypes,
  type NotificationEventType,
} from "./subscriptionsApi";

interface Preferences {
  mention_notifications_enabled: boolean;
  muted_categories: string[];
  muted_events: string[];
}
const path = "/users/me/notification-preferences";

export function NotificationPreferences() {
  const { t: i18nT } = useI18n();
  const [saved, setSaved] = useState<Preferences | null>(null);
  const [draft, setDraft] = useState<Preferences | null>(null);
  const [events, setEvents] = useState<NotificationEventType[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [reload, setReload] = useState(0);
  useEffect(() => {
    let current = true;
    Promise.all([apiFetch<Preferences>(path), listNotificationEventTypes()])
      .then(([prefs, catalog]) => {
        if (!current) return;
        setSaved(prefs);
        setDraft(prefs);
        setEvents(catalog);
        setError(null);
      })
      .catch((err: unknown) => {
        if (current)
          setError(
            err instanceof Error
              ? err.message
              : i18nT("Could not load notification settings"),
          );
      });
    return () => {
      current = false;
    };
  }, [reload, i18nT]);
  const dirty =
    saved !== null && JSON.stringify(saved) !== JSON.stringify(draft);
  const categories = [...new Set(events.map((event) => event.category))].sort();
  const toggle = (
    key: "muted_categories" | "muted_events",
    value: string,
    enabled: boolean,
  ) => {
    setDraft(
      (current) =>
        current && {
          ...current,
          [key]: enabled
            ? current[key].filter((item) => item !== value)
            : [...new Set([...current[key], value])].sort(),
        },
    );
    setConfirmed(false);
  };
  const save = async () => {
    if (!draft) return;
    setSaving(true);
    setError(null);
    setConfirmed(false);
    try {
      const persisted = await apiFetch<Preferences>(path, {
        method: "PATCH",
        body: JSON.stringify({
          muted_categories: draft.muted_categories,
          muted_events: draft.muted_events,
        }),
      });
      setSaved(persisted);
      setDraft(persisted);
      setConfirmed(true);
      window.dispatchEvent(new Event(NOTIFICATIONS_REFRESH_EVENT));
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : i18nT("Could not save notification settings"),
      );
    } finally {
      setSaving(false);
    }
  };
  return (
    <section
      className="mb-6 text-xs"
      aria-label={i18nT("Notifications across all projects")}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
        <div>
          <h2 className="font-semibold">{i18nT("Across all projects")}</h2>
          <p className="mt-1 text-muted-foreground">
            {i18nT(
              "Applies to every project, including future projects, in-app, email, and Slack.",
            )}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span role="status" className="text-muted-foreground">
            {saving
              ? i18nT("Saving…")
              : dirty
                ? i18nT("Unsaved changes")
                : confirmed
                  ? i18nT("Saved")
                  : ""}
          </span>
          <Button size="sm" disabled={!dirty || saving} onClick={save}>
            {i18nT("Save notification settings")}
          </Button>
        </div>
      </div>
      {error && (
        <div role="alert" className="mt-2 text-destructive">
          {error}{" "}
          {!draft && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => setReload((value) => value + 1)}
            >
              {i18nT("Retry")}
            </Button>
          )}
        </div>
      )}
      {!draft ? (
        <p className="py-3 text-muted-foreground">
          {i18nT("Loading notification settings…")}
        </p>
      ) : (
        <fieldset
          disabled={saving}
          className="mt-2 max-h-[28rem] overflow-y-auto divide-y divide-border rounded border border-border"
        >
          {categories.map((category) => {
            const enabled = !draft.muted_categories.includes(category);
            const name = category
              .replaceAll("_", " ")
              .replace(/\b\w/g, (letter) => letter.toUpperCase());
            return (
              <div key={category}>
                <label className="flex items-center gap-2 px-3 py-2 font-medium">
                  <input
                    type="checkbox"
                    checked={enabled}
                    onChange={(event) =>
                      toggle("muted_categories", category, event.target.checked)
                    }
                  />
                  {name}
                </label>
                <details className="px-3 pb-2 text-muted-foreground">
                  <summary className="cursor-pointer text-caption">
                    {i18nT("Individual notifications")}
                  </summary>
                  <div className="mt-1 max-h-48 overflow-y-auto pl-4">
                    {events
                      .filter((event) => event.category === category)
                      .map((event) => (
                        <label
                          key={event.value}
                          className="flex items-start gap-2 py-1.5 text-foreground"
                        >
                          <input
                            type="checkbox"
                            className="mt-0.5"
                            checked={
                              enabled &&
                              !draft.muted_events.includes(event.value)
                            }
                            disabled={!enabled}
                            onChange={(change) =>
                              toggle(
                                "muted_events",
                                event.value,
                                change.target.checked,
                              )
                            }
                          />
                          <span>{event.label}</span>
                        </label>
                      ))}
                  </div>
                </details>
              </div>
            );
          })}
        </fieldset>
      )}
    </section>
  );
}
