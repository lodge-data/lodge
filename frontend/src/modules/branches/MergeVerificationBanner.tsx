import { useI18n } from "@/lib/i18n";
import type { MergeVerification } from "./api";

/** What the post-merge check found: Main after the merge against the branch before it. */
export function MergeVerificationBanner({
  verification,
}: {
  verification: MergeVerification;
}) {
  const { t: i18nT } = useI18n();
  const { status } = verification;
  if (status === "pending") {
    return (
      <p
        role="status"
        className="shrink-0 border-b px-3 py-1.5 text-caption text-muted-foreground"
      >
        {i18nT("Checking that Main shows what the branch showed…")}
      </p>
    );
  }
  if (status === "verified") {
    return (
      <p
        role="status"
        className="shrink-0 border-b bg-emerald-500/8 px-3 py-1.5 text-caption"
      >
        <span className="font-medium text-emerald-700 dark:text-emerald-400">
          {i18nT("Merge verified")}
        </span>{" "}
        <span className="text-muted-foreground">
          {i18nT("Main shows what the branch showed for {value0} checked items.", {
            value0: verification.compared_entities,
          })}
        </span>
      </p>
    );
  }
  if (status !== "differences") {
    return (
      <p
        role="status"
        className="shrink-0 border-b bg-amber-500/12 px-3 py-1.5 text-caption"
      >
        <span className="font-medium">{i18nT("Merge not verified")}</span>{" "}
        <span className="break-words text-muted-foreground">
          {verification.error ??
            i18nT("The check did not finish. The merge itself completed.")}
        </span>
      </p>
    );
  }
  const found = [
    ...verification.differences,
    ...verification.reference_problems,
  ];
  return (
    <div
      role="alert"
      className="max-h-48 shrink-0 overflow-y-auto border-b bg-destructive/8 px-3 py-1.5 text-caption"
    >
      <p>
        <span className="font-medium text-destructive">
          {i18nT("Merge differences found")}
        </span>{" "}
        <span className="text-muted-foreground">
          {i18nT(
            "Main does not show everything the branch showed ({value0} differences). The merge was kept; nothing was undone.",
            { value0: found.length },
          )}
        </span>
      </p>
      {verification.residual_rows > 0 ? (
        <p className="text-muted-foreground">
          {i18nT(
            "{value0} changes that were not merged were kept aside; they may explain some differences.",
            { value0: verification.residual_rows },
          )}
        </p>
      ) : null}
      <details>
        <summary className="cursor-pointer text-muted-foreground">
          {i18nT("Show differences")}
        </summary>
        <ul className="mt-1 space-y-0.5 font-mono">
          {found.map((line, index) => (
            <li key={index} className="break-words">
              {line}
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}
