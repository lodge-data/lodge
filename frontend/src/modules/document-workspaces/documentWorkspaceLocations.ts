export interface WorkspaceParagraph {
  index: number;
  content: string;
}

export function splitDocumentWorkspaceParagraphs(
  text: string,
): WorkspaceParagraph[] {
  return text
    .trim()
    .split(/\n{2,}/)
    .map((part) => part.trim())
    .filter((content) => content.length > 0)
    .map((content, index) => ({ index, content }));
}
