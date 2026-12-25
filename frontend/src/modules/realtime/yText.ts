import * as Y from "yjs";

export function replaceYText(ytext: Y.Text, current: string, next: string) {
  if (current === next) return;

  let prefix = 0;
  const maxPrefix = Math.min(current.length, next.length);
  while (prefix < maxPrefix && current[prefix] === next[prefix]) {
    prefix += 1;
  }

  let suffix = 0;
  const maxSuffix = Math.min(current.length - prefix, next.length - prefix);
  while (
    suffix < maxSuffix &&
    current[current.length - 1 - suffix] === next[next.length - 1 - suffix]
  ) {
    suffix += 1;
  }

  const deleteLength = current.length - prefix - suffix;
  const insertText = next.slice(prefix, next.length - suffix);
  ytext.doc?.transact(() => {
    if (deleteLength > 0) ytext.delete(prefix, deleteLength);
    if (insertText) ytext.insert(prefix, insertText);
  }, "realtime-text-editor");
}
