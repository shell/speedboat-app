/** Distance from the bottom (px) within which scrolling down re-attaches the view to the stream. */
export const STICK_THRESHOLD_PX = 40;

export type ScrollSample = { prevTop: number; top: number; scrollHeight: number; clientHeight: number };

/**
 * Whether the transcript should keep following the stream after a scroll event.
 * Any upward movement detaches, even a few pixels, so slow trackpad scrolls aren't undone by the
 * next delta. Moving down (or staying put) near the bottom re-attaches. Callers record `prevTop`
 * after their own programmatic scrolls, so those never read as upward movement. An upward move
 * that still ends at the very bottom (content shrank and the browser clamped scrollTop) keeps
 * following.
 */
export function nextStick(stick: boolean, s: ScrollSample): boolean {
  const distance = s.scrollHeight - s.top - s.clientHeight;
  if (s.top < s.prevTop && distance > 1) return false;
  if (distance < STICK_THRESHOLD_PX) return true;
  return stick;
}

const UP_KEYS = new Set(["ArrowUp", "PageUp", "Home"]);

/** Keys that scroll the transcript upward (Shift+Space is page-up in browsers). */
export function isUpwardScrollKey(e: { key: string; shiftKey: boolean }): boolean {
  return UP_KEYS.has(e.key) || (e.key === " " && e.shiftKey);
}
