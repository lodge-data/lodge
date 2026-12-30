import { useI18n } from "@/lib/i18n";
import { DropFiles } from "./DropFiles";

/** Drag a file anywhere on the page, or press this to choose one. */
export function FilePicker({
  instead = false,
  onFiles,
}: {
  /** The AI asked for a connection, and a file does the same job. */
  instead?: boolean;
  onFiles: (files: File[]) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <label className="lw-pick">
      <b>{instead ? i18nT("Or drag the file here") : i18nT("Drag a file here")}</b>
      <span>{i18nT("or choose one")}</span>
      <input
        type="file"
        multiple
        onChange={(event) => {
          const files = [...(event.target.files ?? [])];
          // Choosing the same file again has to count as a choice.
          event.target.value = "";
          if (files.length) onFiles(files);
        }}
      />
      <DropFiles onFiles={onFiles} />
    </label>
  );
}
