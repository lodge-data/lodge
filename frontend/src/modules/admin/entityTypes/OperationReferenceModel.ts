export function parseObjectReference(value: string): { kind: string; source: string } {
  const trimmed = value.trim();
  if (!trimmed || trimmed === "target") return { kind: "target", source: "" };
  if (trimmed.startsWith("created:")) return { kind: "created", source: trimmed.slice(8) };
  if (trimmed.startsWith("param:")) return { kind: "param", source: trimmed.slice(6) };
  return { kind: "custom", source: trimmed };
}
