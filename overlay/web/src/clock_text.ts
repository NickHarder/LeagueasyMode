/** Times in words, shared by the overlay's widgets and the post-game window. */

const SECONDS_PER_MINUTE = 60;

/** Return a duration as minutes and seconds, rounded up: 61.2 seconds is "1:02". */
export function formatCountdown(remainingSeconds: number): string {
  const wholeSeconds = Math.max(0, Math.ceil(remainingSeconds));
  const minutes = Math.floor(wholeSeconds / SECONDS_PER_MINUTE);
  const seconds = wholeSeconds % SECONDS_PER_MINUTE;
  return `${minutes}:${seconds.toString().padStart(2, "0")}`;
}

/** Return a game time as minutes and seconds, to the nearest second: "31:24". */
export function formatClock(seconds: number): string {
  return formatCountdown(Math.round(seconds));
}
