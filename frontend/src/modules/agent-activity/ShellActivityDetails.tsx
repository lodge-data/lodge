import { defineSourceText, useI18n } from "@/lib/i18n";
import { ActivityCodeBlock } from "./ActivityCodeBlock";

export function ShellActivityDetails({
  input,
  result,
}: {
  input?: Record<string, unknown>;
  result?: Record<string, unknown>;
}) {
  const { rich: i18nRich } = useI18n();
  const command = typeof input?.command === "string" ? input.command : "";
  const stdout =
    typeof result?.stdout_preview === "string" ? result.stdout_preview : "";
  const stderr =
    typeof result?.stderr_preview === "string" ? result.stderr_preview : "";
  const stdoutPath =
    typeof result?.stdout_complete_path === "string"
      ? result.stdout_complete_path
      : null;
  const stderrPath =
    typeof result?.stderr_complete_path === "string"
      ? result.stderr_complete_path
      : null;
  const returnCode =
    typeof result?.returncode === "number" ? result.returncode : null;

  return (
    <div className="space-y-2">
      {command ? <ActivityCodeBlock code={command} language="bash" /> : null}
      {stdout ? (
        <ActivityCodeBlock
          code={stdout}
          language="text"
          label={defineSourceText("Output")}
        />
      ) : null}
      {stderr ? (
        <ActivityCodeBlock
          code={stderr}
          language="text"
          label={defineSourceText("Error output")}
        />
      ) : null}
      {returnCode !== null ? (
        <div className="text-caption text-muted-foreground tabular-nums">
          {i18nRich("Exit status {value0}", { value0: returnCode })}
        </div>
      ) : null}
      {stdoutPath || stderrPath ? (
        <div className="min-w-0 space-y-1 text-caption text-muted-foreground">
          {stdoutPath ? (
            <div className="min-w-0">
              {i18nRich("Complete output:<tag0>{value0}</tag0>", {
                value0: stdoutPath,
                tag0: (chunks) => <code className="break-all">{chunks}</code>,
              })}
            </div>
          ) : null}
          {stderrPath ? (
            <div className="min-w-0">
              {i18nRich("Complete error output: <tag0>{value0}</tag0>", {
                value0: stderrPath,
                tag0: (chunks) => <code className="break-all">{chunks}</code>,
              })}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
