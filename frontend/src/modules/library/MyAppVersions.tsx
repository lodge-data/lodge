import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { IconAppWindow } from "@tabler/icons-react";

import { useI18n } from "@/lib/i18n";
import { libraryApi } from "./api";
import { formatModified } from "./libraryFormat";
import type { AppTestVersion } from "./types";

/** The caller's own changed versions of the project's apps, each one click away.
 *
 * An assistant changes an app on a branch of its own, which the person never
 * named and would not know to look for. */
export function MyAppVersions({
  projectId,
  revision,
}: {
  projectId: string;
  revision: number;
}) {
  const { t: i18nT } = useI18n();
  const [versions, setVersions] = useState<AppTestVersion[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    libraryApi
      .myAppVersions(projectId)
      .then((found) => {
        if (!live) return;
        setVersions(found);
        setError("");
      })
      .catch((cause: unknown) => {
        if (live) setError(cause instanceof Error ? cause.message : "");
      });
    return () => {
      live = false;
    };
  }, [projectId, revision]);

  if (error)
    return (
      <p role="alert" className="shrink-0 border-b px-3 py-2 text-xs">
        {i18nT("Your test versions could not be loaded: {error}", { error })}
      </p>
    );
  if (versions.length === 0) return null;
  return (
    <section
      aria-label={i18nT("Your test versions")}
      className="flex max-h-56 shrink-0 flex-col gap-1 overflow-y-auto border-b px-3 py-2"
    >
      <h2 className="text-xs font-medium text-foreground">
        {i18nT("Your test versions")}
      </h2>
      <p className="text-xs text-muted-foreground">
        {i18nT("Apps you changed that nobody else's version includes yet.")}
      </p>
      <ul className="flex flex-col">
        {versions.map((version) => (
          <li key={`${version.branch_id}:${version.app_id}`}>
            <Link
              to={`/projects/${projectId}/apps/${version.app_id}/run?branch=${version.branch_id}`}
              className="flex min-w-0 items-center gap-2 rounded-md px-1.5 py-1.5 text-sm hover:bg-surface-hover"
            >
              <IconAppWindow
                aria-hidden
                size={16}
                className="shrink-0 text-muted-foreground"
              />
              <span className="min-w-0 break-words">
                {version.branch_name}
                <span className="text-muted-foreground"> · {version.name}</span>
              </span>
              <span className="ml-auto shrink-0 text-xs text-muted-foreground">
                {formatModified(version.updated_at)}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
