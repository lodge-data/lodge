import type { WelcomeAI } from "./model";

/** The AI's own mark. The name is always written next to it. */
export function AILogo({ ai }: { ai: WelcomeAI }) {
  return (
    <img
      className="lw-logo"
      data-ai={ai}
      src={ai === "lodge" ? "/branding/lodge-icon-white.svg" : `/welcome/ai/${ai}.svg`}
      alt=""
    />
  );
}
