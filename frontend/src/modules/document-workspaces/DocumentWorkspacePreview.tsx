import { MarkdownText } from "@/components/shared/MarkdownText";
import { useI18n } from "@/lib/i18n";

export function DocumentWorkspacePreview({ text }: { text: string }) {
  const { t: i18nT } = useI18n();
  return (
    <div
      data-testid="document-workspace-preview"
      className="prose prose-sm dark:prose-invert border-border min-h-0 max-w-none overflow-auto rounded-md border bg-background px-6 py-5"
    >
      <MarkdownText
        components={{
          a: (props) => (
            <a
              {...props}
              target="_blank"
              rel="noreferrer"
              className="text-primary underline underline-offset-4"
            />
          ),
        }}
      >
        {text || i18nT("_No content yet._")}
      </MarkdownText>
    </div>
  );
}
