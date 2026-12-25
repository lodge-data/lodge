import type { EntityResolutionRun } from "@/modules/admin/entityResolutionTypes";
import { formatNumber, useI18n } from "@/lib/i18n";

export function ResolutionPassHistory({
  run,
}: {
  run?: EntityResolutionRun | null;
}) {
  const { locale } = useI18n();
  const passes = run?.metadata_json?.resolution_cycle?.passes ?? [];
  const current = run?.progress?.detail?.pass_number;
  if (!passes.length && !current) return null;
  const count = (value?: number) =>
    typeof value === "number" ? formatNumber(value, locale) : "—";
  return (
    <section
      aria-label="Resolution pass history"
      className="border-b border-border"
    >
      <div className="px-3 py-2 text-xs font-medium">Pass history</div>
      <div className="max-h-52 overflow-auto">
        <table className="w-full text-left text-xs">
          <thead className="sticky top-0 bg-background text-muted-foreground">
            <tr>
              {[
                "Pass",
                "Candidates",
                "Needs review",
                "Kept separate",
                "Related, distinct",
                "Merges applied",
              ].map((label) => (
                <th key={label} className="px-3 py-1.5 font-medium">
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {passes.map((pass) => (
              <tr key={pass.pass_number} className="border-t border-border">
                <td className="px-3 py-1.5">{pass.pass_number} · Complete</td>
                {[
                  pass.fresh_candidates,
                  pass.review,
                  pass.cannot_link,
                  pass.specialization,
                  pass.applied_auto_merges,
                ].map((value, index) => (
                  <td key={index} className="px-3 py-1.5 tabular-nums">
                    {count(value)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {current && !passes.some((pass) => pass.pass_number === current) ? (
        <p className="px-3 py-2 text-xs text-muted-foreground">
          Pass {current} · {count(run?.progress.detail?.pairs_scored)} scored /{" "}
          {count(run?.progress.detail?.pairs_total)} found so far. More
          candidates may be discovered.
        </p>
      ) : null}
    </section>
  );
}
