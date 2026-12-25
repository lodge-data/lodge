/**
 * The app frame's sandbox, applied both by the iframe attribute and by the host
 * page's CSP. The browser applies the stricter of the two, so both carry it.
 *
 * - `allow-forms` lets a form's submit event reach app code: without it the
 *   browser aborts the submission before the event fires, so a button that
 *   submits a form does nothing. The host CSP's `form-action 'none'` still
 *   blocks every real submission, so no form can navigate or send data anywhere.
 * - `allow-downloads` lets an export button save a file the app built (an
 *   anchor with `download` and a Blob URL). Chrome allows a download from a
 *   cross-origin frame only after a click. Other browsers may not require one,
 *   which leaves an app no more able to download than any web page.
 *
 * Left out on purpose: `allow-modals` (a native dialog from an app could pose
 * as Lodge or the browser), `allow-popups` (the host opens external links for
 * the app), and `allow-same-origin` (the app must stay an opaque origin).
 */
export const APP_FRAME_SANDBOX = "allow-scripts allow-forms allow-downloads";

/**
 * The frame's permissions policy. Writing to the clipboard from a click lets
 * a copy button work. Reading the clipboard stays unavailable.
 */
export const APP_FRAME_PERMISSIONS = "clipboard-write";
