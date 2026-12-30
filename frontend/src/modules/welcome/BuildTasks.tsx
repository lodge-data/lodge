import { useI18n } from "@/lib/i18n";
import type { AppProgress } from "./appProgress";
import type { BuildMap } from "./useBuildMap";

/** Data, meaning, app: each ticks off when Lodge holds it, not when an AI says so. */
export function BuildTasks({
  map,
  dataIn,
  appName = null,
  progress = null,
}: {
  map: BuildMap;
  dataIn: boolean;
  appName?: string | null;
  progress?: AppProgress | null;
}) {
  const { t: i18nT } = useI18n();
  const records = Object.values(map.counts).reduce((sum, count) => sum + count, 0);
  const appDetail = () => {
    // The app's name can come before the records it will show.
    if (!appName || !progress || records === 0) return appName ?? undefined;
    if (progress.doing === "writing")
      return i18nT("{value0}. Writing the screens.", { value0: appName });
    if (!progress.control) return i18nT("{value0}. Trying it out.", { value0: appName });
    return i18nT("{value0}. Trying it out: {value1}", {
      value0: appName,
      value1: progress.control,
    });
  };
  const tasks = [
    {
      done: dataIn || map.data.length > 0,
      text: i18nT("Bring in your data"),
      detail: map.data.map((item) => item.name).join(", "),
    },
    {
      // Objects come first, then their links and records.
      done: records > 0,
      text: i18nT("Work out what it means"),
      detail: map.objects.length
        ? i18nT("Objects: {value0}. Links: {value1}. Records: {value2}.", {
            value0: map.objects.length,
            value1: map.links.length,
            value2: records,
          })
        : undefined,
    },
    { done: false, text: i18nT("Build your app"), detail: appDetail() },
  ];
  const now = tasks.findIndex((task) => !task.done);
  return (
    <ol className="lw-tasks">
      {tasks.map((task, index) => (
        <li key={task.text} data-state={task.done ? "done" : index === now ? "now" : "next"}>
          <span>
            {task.text}
            {task.detail ? <small>{task.detail}</small> : null}
          </span>
        </li>
      ))}
    </ol>
  );
}
