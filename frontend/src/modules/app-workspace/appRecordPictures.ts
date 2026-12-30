/**
 * Shows a record's `avatar_url` in an app the way any page would.
 *
 * An app runs in a frame with no origin of its own and no network, so an
 * `<img src>` naming a Lodge address is refused before it is asked for. This
 * module, served to the frame as part of `@lodge/sdk`, reads those pictures
 * over the app's own data channel instead, as the person viewing it, and only
 * once they come near the screen.
 */

const RECORD_PICTURE =
  /^(?:https?:\/\/[^/]+)?\/api\/assets\/entity\/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\/avatar(?:[?#].*)?$/i;
const MAX_KEPT = 1_000;
const NEAR_SCREEN = "600px";

type LoadPicture = (entityId: string) => Promise<string | null>;

export function recordPictureId(address: unknown): string | null {
  const match = RECORD_PICTURE.exec(String(address ?? ""));
  return match ? match[1]!.toLowerCase() : null;
}

/** `load` resolves to an object URL this module owns, or null for no picture. */
export function showRecordPictures(load: LoadPicture): void {
  const image = globalThis.HTMLImageElement?.prototype;
  const source = image && Object.getOwnPropertyDescriptor(image, "src");
  if (!image || !source?.set) return;
  const setSource = source.set;
  const setAttribute = image.setAttribute;
  const removeAttribute = image.removeAttribute;
  const wanted = new WeakMap<HTMLImageElement, string>();
  const kept = new Map<string, Promise<string | null>>();

  const picture = (entityId: string): Promise<string | null> => {
    const found = kept.get(entityId) ?? load(entityId);
    kept.delete(entityId);
    kept.set(entityId, found);
    found.catch(() => kept.delete(entityId));
    if (kept.size > MAX_KEPT) {
      const [oldest, address] = kept.entries().next().value!;
      kept.delete(oldest);
      void address.then(
        (url) => url && URL.revokeObjectURL(url),
        () => undefined,
      );
    }
    return found;
  };

  const show = async (element: HTMLImageElement) => {
    const entityId = wanted.get(element);
    if (!entityId) return;
    const url = await picture(entityId).catch(() => null);
    if (wanted.get(element) !== entityId) return;
    wanted.delete(element);
    // The app falls back to its icon the way it would for any missing picture.
    if (url) setSource.call(element, url);
    else element.dispatchEvent(new Event("error"));
  };

  const near =
    typeof IntersectionObserver === "function"
      ? new IntersectionObserver(
          (entries) => {
            for (const entry of entries) {
              if (!entry.isIntersecting) continue;
              near?.unobserve(entry.target);
              void show(entry.target as HTMLImageElement);
            }
          },
          { rootMargin: NEAR_SCREEN },
        )
      : null;

  const assign = (element: HTMLImageElement, address: unknown): boolean => {
    const entityId = recordPictureId(address);
    near?.unobserve(element);
    wanted.delete(element);
    if (!entityId) return false;
    wanted.set(element, entityId);
    removeAttribute.call(element, "src");
    if (near) near.observe(element);
    else void show(element);
    return true;
  };

  Object.defineProperty(image, "src", {
    ...source,
    set(this: HTMLImageElement, address: string) {
      if (!assign(this, address)) setSource.call(this, address);
    },
  });
  image.setAttribute = function (name: string, value: string) {
    if (name.toLowerCase() === "src" && assign(this, value)) return;
    setAttribute.call(this, name, value);
  };
  image.removeAttribute = function (name: string) {
    if (name.toLowerCase() === "src") assign(this, null);
    removeAttribute.call(this, name);
  };
}
