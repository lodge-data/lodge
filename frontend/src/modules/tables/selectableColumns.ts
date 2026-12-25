export function isUserSelectableColumnName(name: string): boolean {
  return !name.startsWith("_lodge_");
}
