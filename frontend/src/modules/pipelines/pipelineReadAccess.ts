import { hasApiStatus } from "@/api/client";
import { getViewAs } from "@/api/viewAs";
import { defineSourceText } from "@/lib/i18n";

/** ``read``'s rows, or none when the reader lacks the capability they need. */
export function noneWhenRefused<T>(read: Promise<T[]>): Promise<T[]> {
  return read.catch((error: unknown) => {
    if (hasApiStatus(error, 403)) return [];
    throw error;
  });
}

/** Why a pipeline could not be loaded, in words a reader can act on.
 *
 * A refusal names who cannot open the pipeline (the viewed person, while
 * viewing as someone) rather than the capability it lacks. */
export function pipelineLoadError(error: unknown): string {
  if (hasApiStatus(error, 403)) {
    const viewing = getViewAs();
    return viewing
      ? defineSourceText("{label} cannot open this pipeline.", {
          label: viewing.label,
        })
      : defineSourceText("You cannot open this pipeline.");
  }
  return error instanceof Error
    ? error.message
    : defineSourceText("Failed to load pipeline");
}
