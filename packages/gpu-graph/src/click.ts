/**
 * Decide when a press and release on the graph is a click.
 *
 * deck.gl's own click recognizer also requires the press to last under
 * 250 ms, measured on the main thread. Its pointer-down handler runs a
 * synchronous pick first, and on a slow GPU (a VM, remote desktop, weak
 * integrated graphics, or a software renderer) a pick of a large window can
 * take longer than that, so the click is silently dropped. A click here is
 * only about position: the same primary pointer released within
 * ``CLICK_SLOP_PX`` of where it went down, however long that took.
 */

/** Movement allowed between press and release before it counts as a drag. */
export const CLICK_SLOP_PX = 4;

export interface ClickPointer {
  pointerId: number;
  button: number;
  isPrimary: boolean;
  clientX: number;
  clientY: number;
}

export class ClickTracker {
  private pressed: { pointerId: number; x: number; y: number } | null = null;

  /** Record a press. Only the primary pointer's main button can click. */
  down(event: ClickPointer): void {
    this.pressed =
      event.isPrimary && event.button === 0
        ? { pointerId: event.pointerId, x: event.clientX, y: event.clientY }
        : null;
  }

  /** Forget the press once it has moved too far to be a click. */
  move(event: ClickPointer): void {
    if (this.pressed && this.pressed.pointerId === event.pointerId && this.movedTooFar(event)) {
      this.pressed = null;
    }
  }

  /** Whether this release completes a click. A press is used at most once. */
  up(event: ClickPointer): boolean {
    const pressed = this.pressed;
    this.pressed = null;
    return pressed !== null && pressed.pointerId === event.pointerId && !this.movedFrom(pressed, event);
  }

  /** A cancelled press (the browser took the pointer) never clicks. */
  cancel(): void {
    this.pressed = null;
  }

  private movedTooFar(event: ClickPointer): boolean {
    return this.pressed !== null && this.movedFrom(this.pressed, event);
  }

  private movedFrom(pressed: { x: number; y: number }, event: ClickPointer): boolean {
    return Math.hypot(event.clientX - pressed.x, event.clientY - pressed.y) > CLICK_SLOP_PX;
  }
}
