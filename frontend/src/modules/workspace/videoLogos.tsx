import { createArtifactLogo } from "./createArtifactLogo";

export const VideoLogo = createArtifactLogo(() => (
  <>
    <rect x="3.5" y="5" width="17" height="14" rx="2" fill="#7c3aed" />
    <path d="m10 9 6 3-6 3z" fill="#f5f3ff" />
    <path d="M6.5 7.5h11M6.5 16.5h11" stroke="#a78bfa" strokeWidth="1" />
  </>
));

/** The Video Workspace mark is deliberately not the Video mark.
 *  Video is the governed media asset; the workspace is the analysis
 *  surface over it, so the workspace keeps the frame silhouette but
 *  trades violet for indigo and swaps the sprocket rails for a
 *  marked-up scrub track. Sharing one icon made the two kinds
 *  indistinguishable in the gallery, search, and the launcher. */
export const VideoWorkspaceLogo = createArtifactLogo(() => (
  <>
    <rect x="3" y="4" width="18" height="11.5" rx="2" fill="#4338ca" />
    <path d="m10.1 7.4 5.1 2.85-5.1 2.85z" fill="#eef2ff" />
    <rect x="3" y="17" width="18" height="3" rx="1.5" fill="#a5b4fc" />
    <rect x="6.4" y="16.2" width="1.6" height="4.6" rx=".8" fill="#312e81" />
    <rect x="13.6" y="16.2" width="1.6" height="4.6" rx=".8" fill="#312e81" />
  </>
));
