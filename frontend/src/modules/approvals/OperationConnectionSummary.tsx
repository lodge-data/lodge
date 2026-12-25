import { defineSourceText } from "@/lib/i18n";

export function OperationConnectionSummary({
  result,
}: {
  result?: Record<string, unknown> | null;
}) {
  const config = result?.config as Record<string, unknown> | undefined;
  if (typeof config?.connection_name !== "string") return null;
  return (
    <p className="text-xs text-muted-foreground">
      {defineSourceText("Connected account: {name}", {
        name: config.connection_name,
      })}
    </p>
  );
}
