export function parseRevertSelection(value: string): string[] | null {
  const ids = value
    .trim()
    .split(/[\s,]+/)
    .filter(Boolean)
    .map((id) => id.toLowerCase());
  if (!ids.length || ids.length > 20_000 || new Set(ids).size !== ids.length)
    return null;
  return ids.every((id) =>
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(id),
  )
    ? ids
    : null;
}

export type RebaseResolution = Record<string, string> & {
  keep: "branch" | "main";
  main_fingerprint: string;
};

export function parseRebaseSelection(value: string): {
  change_ids: string[];
  resolutions: Record<string, RebaseResolution>;
} | null {
  const lines = value
    .trim()
    .split(/\r?\n/)
    .filter((line) => line.trim());
  const ids: string[] = [];
  const resolutions: Record<string, RebaseResolution> = {};
  for (const line of lines) {
    const [rawId, rawKeep, rawFingerprint, ...fields] = line
      .trim()
      .split(/[\s,]+/);
    const id = rawId?.toLowerCase();
    const keep = rawKeep?.toLowerCase();
    const fingerprint = rawFingerprint?.toLowerCase();
    if (
      fields.length > 100 ||
      !id ||
      (keep && (!fingerprint || !["branch", "main"].includes(keep)))
    )
      return null;
    if (fingerprint && !/^[0-9a-f]{64}$/.test(fingerprint)) return null;
    ids.push(id);
    if (keep) {
      resolutions[id] = {
        keep: keep as "branch" | "main",
        main_fingerprint: fingerprint,
      };
      const paths: string[] = [];
      for (const field of fields) {
        const match = /^field:(\/[^=]*)=(main|branch)$/.exec(field);
        if (!match) return null;
        let pointer: string;
        try {
          pointer = decodeURIComponent(match[1]);
        } catch {
          return null;
        }
        if (pointer.length > 1024 || /~(?![01])/.test(pointer)) return null;
        const root = pointer.split("/")[1];
        if (
          !root ||
          [
            "id",
            "project_branch_id",
            "project_id",
            "tenant_id",
            "created_at",
            "updated_at",
          ].includes(root)
        )
          return null;
        if (
          paths.some(
            (path) =>
              pointer === path ||
              pointer.startsWith(path + "/") ||
              path.startsWith(pointer + "/"),
          )
        )
          return null;
        paths.push(pointer);
        resolutions[id][`field:${pointer}`] = match[2];
      }
    }
  }
  return parseRevertSelection(ids.join("\n"))
    ? { change_ids: ids, resolutions }
    : null;
}
