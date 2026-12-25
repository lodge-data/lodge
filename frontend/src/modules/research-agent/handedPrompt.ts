/**
 * A prompt the app hands to the research view to send by itself.
 *
 * ``?q=`` in the URL carries the text, so a reload or a copied link still shows
 * it. Sending it unasked is reserved for navigations made inside the app, which
 * carry the same text in history state: a page elsewhere can link to a URL but
 * cannot set its history state, so a crafted link only fills the composer and
 * the person decides whether to send it.
 */
export interface HandedPromptState {
  sendPrompt: string;
}

export function handedPrompt(prompt: string): HandedPromptState {
  return { sendPrompt: prompt };
}

export function handedPromptOf(state: unknown): string | null {
  if (typeof state !== "object" || state === null) return null;
  const prompt = (state as Partial<HandedPromptState>).sendPrompt;
  return typeof prompt === "string" ? prompt : null;
}
