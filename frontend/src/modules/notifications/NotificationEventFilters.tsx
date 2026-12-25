import { useI18n } from "@/lib/i18n";
import type { NotificationEventType } from "./subscriptionsApi";

type Patterns = Record<string, unknown>;
export function NotificationEventFilters({
  value,
  onChange,
  events,
  disabled = false,
}: {
  value: Patterns;
  onChange: (value: Patterns) => void;
  events: NotificationEventType[];
  disabled?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const topics = [
    ...new Set(events.map((event) => event.value.split(".")[0])),
  ].sort();
  const change = (key: string, pattern: string, checked: boolean) => {
    const selected = (value[key] as string[] | undefined) ?? [];
    onChange({
      ...value,
      [key]: checked
        ? [...new Set([...selected, pattern])]
        : selected.filter((item) => item !== pattern),
    });
  };
  return (
    <fieldset
      disabled={disabled}
      className="grid min-w-0 gap-3 text-xs sm:grid-cols-2"
    >
      {(["include", "exclude"] as const).map((key) => {
        const selected = (value[key] as string[] | undefined) ?? [];
        const known = new Set([
          "*",
          ...topics.map((topic) => `${topic}.*`),
          ...events.map((event) => event.value),
        ]);
        return (
          <section key={key} className="min-w-0">
            <h4 className="mb-1 font-medium">
              {key === "include" ? i18nT("Receive only") : i18nT("Mute")}
            </h4>
            <p className="mb-2 text-caption text-muted-foreground">
              {key === "include"
                ? i18nT("No selection means all activity.")
                : i18nT("Muted topics override received activity.")}
            </p>
            <div className="max-h-64 overflow-y-auto divide-y divide-border rounded border border-border">
              <label className="flex items-center gap-2 px-2 py-1.5">
                <input
                  type="checkbox"
                  checked={selected.includes("*")}
                  onChange={(event) => change(key, "*", event.target.checked)}
                />
                {i18nT("All activity")}
              </label>
              {topics.map((topic) => {
                const pattern = `${topic}.*`;
                const groupSelected = selected.includes(pattern);
                return (
                  <div key={topic}>
                    <label className="flex items-center gap-2 px-2 py-1.5">
                      <input
                        type="checkbox"
                        checked={groupSelected || selected.includes("*")}
                        disabled={selected.includes("*")}
                        onChange={(event) =>
                          change(key, pattern, event.target.checked)
                        }
                      />
                      {topic
                        .replaceAll("_", " ")
                        .replace(/\b\w/g, (letter) => letter.toUpperCase())}
                    </label>
                    <details className="px-2 pb-1.5 text-muted-foreground">
                      <summary className="cursor-pointer text-caption">
                        {i18nT("Individual notifications")}
                      </summary>
                      <div className="pl-3">
                        {events
                          .filter((event) =>
                            event.value.startsWith(`${topic}.`),
                          )
                          .map((event) => (
                            <label
                              key={event.value}
                              className="flex items-start gap-2 py-1.5 text-foreground"
                            >
                              <input
                                type="checkbox"
                                className="mt-0.5"
                                checked={
                                  selected.includes(event.value) ||
                                  groupSelected ||
                                  selected.includes("*")
                                }
                                disabled={
                                  groupSelected || selected.includes("*")
                                }
                                onChange={(changeEvent) =>
                                  change(
                                    key,
                                    event.value,
                                    changeEvent.target.checked,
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
              {selected
                .filter((pattern) => !known.has(pattern))
                .map((pattern) => (
                  <label
                    key={pattern}
                    className="flex items-start gap-2 px-2 py-1.5"
                  >
                    <input
                      type="checkbox"
                      checked
                      onChange={() => change(key, pattern, false)}
                    />
                    <span className="break-all">
                      {i18nT("Custom activity rule: {pattern}", { pattern })}
                    </span>
                  </label>
                ))}
            </div>
          </section>
        );
      })}
    </fieldset>
  );
}
