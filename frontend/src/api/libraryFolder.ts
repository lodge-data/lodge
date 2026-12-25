/** Bind creation to its intended folder in the creating transaction. */
export function libraryFolderHeaders(
  folderId?: string,
): Record<string, string> | undefined {
  return folderId ? { "X-Lodge-Library-Folder": folderId } : undefined;
}
