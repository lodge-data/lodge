type ScrollTarget = Pick<HTMLElement, "scrollIntoView">;

/** Keep a newly selected panel in view when it replaces taller content. */
export function revealActiveTab(target: ScrollTarget | null): void {
  target?.scrollIntoView({ block: "start", inline: "nearest" });
}
