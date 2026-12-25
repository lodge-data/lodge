import { statusClass } from "./helpers";
import type { DrReadiness, ObjectStorageReadiness } from "./types";
import { useI18n } from "@/lib/i18n";

export function DatabaseRecoveryGates({
  readiness,
}: {
  readiness: DrReadiness | null;
}) {
  const { t: i18nT } = useI18n();
  if (!readiness) return null;
  return (
    <details className="rounded-lg border border-border bg-muted/10">
      <summary className="cursor-pointer px-3 py-2 text-sm font-medium">
        {i18nT("Technical database recovery gates")}
      </summary>
      <div className="border-t border-border p-3">
        <div className="mb-2 flex items-center justify-between">
          <h2 className="text-sm font-semibold">
            {i18nT("PITR readiness gates")}
          </h2>
          <span className="text-xs text-muted-foreground">
            {readiness.postgres_version ?? i18nT("unknown postgres version")}
          </span>
        </div>
        <GateTable gates={readiness.gates} />
      </div>
    </details>
  );
}

export function ObjectStorageGates({
  objectStorage,
}: {
  objectStorage: ObjectStorageReadiness | null;
}) {
  const { t: i18nT } = useI18n();
  if (!objectStorage) return null;
  return (
    <details className="rounded-lg border border-border bg-muted/10">
      <summary className="cursor-pointer px-3 py-2 text-sm font-medium">
        {i18nT("Technical object-storage durability gates")}
      </summary>
      <div className="border-t border-border p-3">
        <div className="mb-2 flex items-center justify-between">
          <h2 className="text-sm font-semibold">
            {i18nT("Object-storage durability")}
          </h2>
          <span className="text-xs text-muted-foreground">
            {objectStorage.backend_type === "local"
              ? i18nT("local filesystem")
              : i18nT("s3 · {bucket}", {
                  bucket: objectStorage.bucket ?? i18nT("no bucket configured"),
                })}
          </span>
        </div>
        <GateTable gates={objectStorage.gates} />
      </div>
    </details>
  );
}

function GateTable({
  gates,
}: {
  gates: Array<{
    name: string;
    status: string;
    value: string | null;
    message: string;
  }>;
}) {
  const { t: i18nT } = useI18n();
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="bg-muted/30 text-left text-xs text-muted-foreground">
          <th className="px-2 py-1">{i18nT("Gate")}</th>
          <th className="px-2 py-1">{i18nT("Status")}</th>
          <th className="px-2 py-1">{i18nT("Value")}</th>
          <th className="px-2 py-1">{i18nT("Notes")}</th>
        </tr>
      </thead>
      <tbody>
        {gates.map((gate) => (
          <tr key={gate.name} className="border-t border-border">
            <td className="px-2 py-1 font-mono text-xs">{gate.name}</td>
            <td
              className={`px-2 py-1 text-xs font-medium ${statusClass(gate.status)}`}
            >
              {gate.status}
            </td>
            <td className="px-2 py-1 font-mono text-xs">{gate.value ?? "-"}</td>
            <td className="px-2 py-1 text-xs text-muted-foreground">
              {gate.message}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
