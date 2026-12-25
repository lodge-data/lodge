export interface UploadEntry {
  key: string;
  file: File;
  path: string;
}
export interface UploadPlan {
  files: UploadEntry[];
  directories: string[];
}
interface Entry {
  name: string;
  isFile: boolean;
  isDirectory: boolean;
  file?: (
    success: (file: File) => void,
    failure: (error: DOMException) => void,
  ) => void;
  createReader?: () => {
    readEntries: (
      success: (entries: Entry[]) => void,
      failure: (error: DOMException) => void,
    ) => void;
  };
}

export function planFiles(files: File[]): UploadPlan {
  const directories = new Set<string>();
  const entries = files.map((file, index) => {
    const path = file.webkitRelativePath || file.name;
    const parts = path.split("/");
    for (let index = 1; index < parts.length; index++)
      directories.add(parts.slice(0, index).join("/"));
    return { key: String(index), file, path };
  });
  return { files: entries, directories: [...directories] };
}

/** DirectoryReader returns batches; an empty batch is the only end marker. */
export async function planDrop(
  items: DataTransferItemList,
  fallback: File[],
  signal: AbortSignal,
): Promise<UploadPlan> {
  // Entry handles must be captured synchronously while the drop is being dispatched.
  const entries = Array.from(items)
    .map((item) => item.webkitGetAsEntry?.() as Entry | null)
    .filter((entry): entry is Entry => Boolean(entry));
  if (!entries.length) return planFiles(fallback);
  const plan: UploadPlan = { files: [], directories: [] };
  const visit = async (entry: Entry, prefix: string) => {
    signal.throwIfAborted();
    const path = prefix ? `${prefix}/${entry.name}` : entry.name;
    if (entry.isFile && entry.file) {
      const file = await new Promise<File>((resolve, reject) =>
        entry.file!(resolve, reject),
      );
      signal.throwIfAborted();
      plan.files.push({ key: String(plan.files.length), file, path });
    } else if (entry.isDirectory && entry.createReader) {
      plan.directories.push(path);
      const reader = entry.createReader();
      while (true) {
        signal.throwIfAborted();
        const batch = await new Promise<Entry[]>((resolve, reject) =>
          reader.readEntries(resolve, reject),
        );
        if (!batch.length) break;
        for (const child of batch) await visit(child, path);
      }
    }
  };
  for (const entry of entries) await visit(entry, "");
  return plan;
}
