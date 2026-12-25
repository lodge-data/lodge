import { Link } from "react-router-dom";
import { useI18n } from "@/lib/i18n";
import type { AccessMode } from "./publicAppAccess";

export function VisitorsCanSee({
  mode,
  projectId,
}: {
  mode: AccessMode;
  projectId: string;
}) {
  const { t: i18nT } = useI18n();
  const organization = mode === "organization";
  return (
    <div className="space-y-3 text-sm">
      <p>
        {organization
          ? i18nT("Each person reads this project's data as themselves:")
          : i18nT(
              "The app reads this project's data as a viewer with no clearances:",
            )}
      </p>
      <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
        <li>
          {organization
            ? i18nT(
                "People in your organization see what the app shows from this project, and from any source projects that approve it, that their own access allows. Nothing marked for restricted or no-public use is shown.",
              )
            : i18nT(
                "Visitors see what the app shows from this project, and from any source projects that approve it, and nothing marked for restricted or no-public use.",
              )}
        </li>
        <li>
          {organization
            ? i18nT(
                "People in your organization can run actions that their existing permissions allow.",
              )
            : i18nT(
                "Signed-in Lodge users can run actions that their existing permissions allow. Anonymous visitors cannot run actions.",
              )}
        </li>
        <li>
          {i18nT(
            "Visits count toward this workspace's request allowance. You can revoke the link at any time.",
          )}
        </li>
      </ul>
      {mode === "link" ? (
        <p className="text-muted-foreground">
          {i18nT(
            "The app itself must also be shared. Review its sharing or move it from My files to a shared folder in Library before publishing.",
          )}{" "}
          <Link
            to={`/projects/${encodeURIComponent(projectId)}/workspace`}
            target="_blank"
            rel="noopener noreferrer"
            className="underline"
          >
            {i18nT("Open Library")}
          </Link>
        </p>
      ) : null}
    </div>
  );
}
