import { useI18n } from "@/lib/i18n";
export interface TransformPayload {
  source_type?: "transform";
  display_name?: string;
  description?: string | null;
  kind?: string;
  source_code?: string;
  inputs?: unknown[];
  output?: { asset_kind?: string | null } | null;
  schedule_cron?: string | null;
  auto_rerun_on_upstream?: boolean;
  tests?: Array<{
    name?: string | null;
    description?: string | null;
    fixture_inputs?: string[];
    expected_row_count?: number | null;
    last_outcome?: string | null;
  }>;
  run?: { last_run_at?: string | null } | null;
  version?: number | null;
}

export function EmbedTransformBody({ body }: { body: TransformPayload }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const tests = body.tests ?? [];
  const source = body.source_code ?? "";
  if (!source.trim()) {
    return (
      <div className="flex h-full items-center justify-center px-4 text-center text-xs text-muted-foreground">
        {i18nT("This transform publication has no source code.")}
      </div>
    );
  }
  return (
    <div className="grid h-full min-h-0 grid-rows-[auto_1fr] bg-background">
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-2 text-caption text-muted-foreground">
        <span className="rounded border border-border px-1.5 py-0.5 uppercase">
          {body.kind ?? i18nT("transform")}
        </span>
        {body.schedule_cron && <span>{body.schedule_cron}</span>}
        {body.auto_rerun_on_upstream && <span>{i18nT("auto-rerun")}</span>}
        {body.output?.asset_kind && (
          <span>
            {i18nRich("outputs {value0}", { value0: body.output.asset_kind })}
          </span>
        )}
        {tests.length > 0 && (
          <span>
            {tests.length} {tests.length === 1 ? i18nT("test") : i18nT("tests")}
          </span>
        )}
      </div>
      <div className="grid min-h-0 grid-cols-1 overflow-hidden md:grid-cols-[minmax(0,1fr)_18rem]">
        <pre className="min-h-0 overflow-auto bg-muted/30 px-4 py-3 text-label leading-relaxed text-foreground">
          <code>{source}</code>
        </pre>
        <aside className="min-h-0 overflow-auto border-t border-border px-3 py-3 text-caption md:border-l md:border-t-0">
          <div className="mb-2 font-medium text-foreground">
            {body.display_name ?? i18nT("Published transform")}
          </div>
          {body.description && (
            <p className="mb-3 text-muted-foreground">{body.description}</p>
          )}
          {tests.length > 0 && (
            <ul className="space-y-2">
              {tests.map((test, index) => (
                <li
                  key={`${test.name ?? "test"}-${index}`}
                  className="border-l-2 border-border pl-2"
                >
                  <div className="font-medium text-foreground">
                    {test.name ?? i18nT("Unnamed test")}
                  </div>
                  {test.description && (
                    <div className="text-muted-foreground">
                      {test.description}
                    </div>
                  )}
                  <div className="text-muted-foreground">
                    {test.last_outcome ?? i18nT("not run")}
                    {typeof test.expected_row_count === "number"
                      ? i18nT("· {value0} expected rows", {
                          value0: test.expected_row_count,
                        })
                      : ""}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </aside>
      </div>
    </div>
  );
}
