import { showErrorToast } from "@/lib/toastBus";
import { apiEnvironmentHeaders, BASE_URL } from "@/api/client";
import type { AssetKind } from "@/modules/workspace/api";
import { defineSourceText } from "@/lib/i18n";

/** Strip path separators and control characters from a filename so
 * the value handed to ``<a download>`` can't escape the user's
 * download directory or carry a header-injection payload, even if a
 * compromised upstream were to slip one through. ``link.download``
 * doesn't execute script, but a ``..`` segment or backslash gets
 * interpreted by some browsers/platforms as path navigation. */
function sanitizeDownloadFilename(name: string): string {
  // Allow ASCII letters/digits, dot, dash, underscore, space. Any
  // other character, including slash, backslash, newline, null, and
  // quote, becomes an underscore.
  return name.replace(/[^A-Za-z0-9._\- ]/g, "_");
}

/** Parse a ``Content-Disposition`` header's ``filename="..."`` (or
 * ``filename*=UTF-8''...`` RFC 5987 form) and return the suggested
 * filename. Returns ``null`` if the header is missing or
 * unparseable; caller falls back to a default. */
function parseFilenameFromContentDisposition(
  header: string | null,
): string | null {
  if (!header) return null;
  // RFC 5987 ``filename*=UTF-8''<percent-encoded>`` takes precedence
  // over plain ``filename=``. Tried first so non-ASCII names are
  // preserved when the server emits both forms.
  const utf8Match = header.match(/filename\*=UTF-8''([^;]+)/i);
  if (utf8Match) {
    try {
      return sanitizeDownloadFilename(decodeURIComponent(utf8Match[1]));
    } catch {
      // Malformed percent-encoding; fall through to plain form.
    }
  }
  const plainMatch = header.match(/filename="?([^";]+)"?/i);
  return plainMatch ? sanitizeDownloadFilename(plainMatch[1]) : null;
}

export async function downloadLineageBundle(asset: {
  kind: AssetKind;
  id: string;
}): Promise<void> {
  let objectUrl: string | null = null;
  try {
    const path = `/assets/${encodeURIComponent(asset.kind)}/${encodeURIComponent(asset.id)}/lineage-bundle.zip`;
    const res = await fetch(`${BASE_URL}${path}`, {
      credentials: "include",
      headers: apiEnvironmentHeaders(undefined, path),
    });
    if (!res.ok) {
      let detail: string | null = null;
      try {
        const body = await res.json();
        if (typeof body?.detail === "string") detail = body.detail;
      } catch {
        // Non-JSON body (nginx 504 HTML, etc.); fall back to status.
      }
      throw new Error(
        detail ??
          defineSourceText("Export failed (HTTP {status})", {
            status: res.status,
          }),
      );
    }
    const blob = await res.blob();
    const filename =
      parseFilenameFromContentDisposition(
        res.headers.get("Content-Disposition"),
      ) ?? `${asset.kind}-${asset.id}-lineage-bundle.zip`;
    objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  } catch (error) {
    showErrorToast(
      error instanceof Error ? error.message : "Failed to download bundle",
    );
  } finally {
    if (objectUrl !== null) {
      const toRevoke = objectUrl;
      setTimeout(() => URL.revokeObjectURL(toRevoke), 100);
    }
  }
}
