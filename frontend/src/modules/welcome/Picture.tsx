import type { ReactNode } from "react";

import { AILogo } from "./AILogo";
import type { WelcomeAI } from "./model";

/** A small drawing of a window. ``light`` is Lodge itself, dark is the AI. */
export function Picture({
  title,
  light = false,
  ai,
  children,
}: {
  title: string;
  light?: boolean;
  ai?: WelcomeAI;
  children: ReactNode;
}) {
  return (
    <div className="lw-win" aria-hidden>
      <div className="lw-bar">
        {light ? <img src="/branding/lodge-icon-white.svg" alt="" /> : null}
        {ai ? <AILogo ai={ai} /> : null}
        {title}
      </div>
      {children}
    </div>
  );
}

export function Bones() {
  return (
    <>
      <div className="lw-bone" style={{ width: "40%" }} />
      <div className="lw-bone" />
      <div className="lw-bone" style={{ width: "70%" }} />
    </>
  );
}
