export function resolveRegionName(currentName: string, draftName: string) {
  return draftName.trim() || currentName;
}
