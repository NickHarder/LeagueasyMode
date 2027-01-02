/**
 * The trends over every recorded game, as the engine sends them, and how the page words them.
 * Mirrors `leagueasymode.game_trends` (`overlay/web/game_trends.schema.json`).
 */

const SECONDS_PER_MINUTE = 60;
const PERCENT = 100;
const NOT_KNOWN = "–";

export type LeftOutReason = "not_a_full_game" | "no_final_numbers" | "damaged" | "unreadable";

/** The three numbers a trend follows; null where no game has the number. */
export interface TrendNumbers {
  readonly deaths_per_minute: number | null;
  readonly damage_share: number | null;
  readonly kill_participation: number | null;
}

/** One game. */
export interface TrendRow extends TrendNumbers {
  readonly recording_name: string;
  readonly started_at: string;
  readonly champion: string;
  readonly mode: string;
  readonly has_won: boolean;
  readonly duration_seconds: number;
  /** Deaths while the player's side had fewer alive; null where nobody counts them. */
  readonly outnumbered_deaths: number | null;
  /** How often the player stayed too long after a big lead; null where nobody counts it. */
  readonly overstays: number | null;
}

/** Some of the games together: their record, and each number's average over them. */
export interface TrendGroup extends TrendNumbers {
  readonly name: string;
  readonly game_count: number;
  readonly win_count: number;
  readonly loss_count: number;
}

/** How many recordings are left out for one reason. */
export interface LeftOutCount {
  readonly reason: LeftOutReason;
  readonly count: number;
}

/** The page's contract. */
export interface GameTrends {
  readonly games: readonly TrendRow[];
  readonly all_games: TrendGroup;
  readonly last_games: TrendGroup | null;
  readonly by_champion: readonly TrendGroup[];
  readonly by_mode: readonly TrendGroup[];
  readonly left_out: readonly LeftOutCount[];
  readonly unread_count: number;
  readonly is_waiting: boolean;
  /** The newest recording still to be read; their names sort by when the games began. */
  readonly newest_unread_recording_name: string | null;
}

// Each reason in words, for one recording and for more.
const LEFT_OUT_WORDS: Readonly<Record<LeftOutReason, readonly [string, string]>> = {
  not_a_full_game: ["remake or Practice Tool game", "remakes or Practice Tool games"],
  no_final_numbers: ["game League sent no final numbers for", "games League sent no final numbers for"],
  damaged: ["damaged copy", "damaged copies"],
  unreadable: ["recording that cannot be read", "recordings that cannot be read"],
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isArrayOf<Item>(value: unknown, isItem: (item: unknown) => item is Item): value is readonly Item[] {
  return Array.isArray(value) && value.every(isItem);
}

function isNumberOrNull(value: unknown): value is number | null {
  return value === null || typeof value === "number";
}

function hasTrendNumbers(value: Record<string, unknown>): boolean {
  return (
    isNumberOrNull(value["deaths_per_minute"]) &&
    isNumberOrNull(value["damage_share"]) &&
    isNumberOrNull(value["kill_participation"])
  );
}

function isTrendRow(value: unknown): value is TrendRow {
  return (
    isRecord(value) &&
    typeof value["recording_name"] === "string" &&
    typeof value["started_at"] === "string" &&
    typeof value["champion"] === "string" &&
    typeof value["mode"] === "string" &&
    typeof value["has_won"] === "boolean" &&
    typeof value["duration_seconds"] === "number" &&
    isNumberOrNull(value["outnumbered_deaths"]) &&
    isNumberOrNull(value["overstays"]) &&
    hasTrendNumbers(value)
  );
}

function isTrendGroup(value: unknown): value is TrendGroup {
  return (
    isRecord(value) &&
    typeof value["name"] === "string" &&
    typeof value["game_count"] === "number" &&
    typeof value["win_count"] === "number" &&
    typeof value["loss_count"] === "number" &&
    hasTrendNumbers(value)
  );
}

function isLeftOutCount(value: unknown): value is LeftOutCount {
  return (
    isRecord(value) &&
    typeof value["reason"] === "string" &&
    Object.hasOwn(LEFT_OUT_WORDS, value["reason"]) &&
    typeof value["count"] === "number"
  );
}

/** Return whether a value is the trends as the engine sends them. */
export function isGameTrends(value: unknown): value is GameTrends {
  return (
    isRecord(value) &&
    isArrayOf(value["games"], isTrendRow) &&
    isTrendGroup(value["all_games"]) &&
    (value["last_games"] === null || isTrendGroup(value["last_games"])) &&
    isArrayOf(value["by_champion"], isTrendGroup) &&
    isArrayOf(value["by_mode"], isTrendGroup) &&
    isArrayOf(value["left_out"], isLeftOutCount) &&
    typeof value["unread_count"] === "number" &&
    (value["newest_unread_recording_name"] === null || typeof value["newest_unread_recording_name"] === "string") &&
    typeof value["is_waiting"] === "boolean"
  );
}

/** Return a count with its noun: "1 game", "12 games". */
function counted(count: number, one: string, more: string): string {
  return `${String(count)} ${count === 1 ? one : more}`;
}

/** Return a share as a whole percentage: "24%"; a dash when it is not known. */
export function shareText(share: number | null): string {
  return share === null ? NOT_KNOWN : `${(share * PERCENT).toFixed(0)}%`;
}

/** Return how often something happened in a minute: "0.45"; a dash when it is not known. */
export function perMinuteText(rate: number | null): string {
  return rate === null ? NOT_KNOWN : rate.toFixed(2);
}

/** Return a game's length as minutes and seconds: "31:24". */
export function lengthText(seconds: number): string {
  const minutes = Math.floor(seconds / SECONDS_PER_MINUTE);
  return `${String(minutes)}:${String(seconds % SECONDS_PER_MINUTE).padStart(2, "0")}`;
}

/** Return the day a game was played, where the player is: "Dec 1, 2026". */
export function dayText(isoText: string): string {
  const time = new Date(isoText);
  return Number.isNaN(time.getTime())
    ? NOT_KNOWN
    : new Intl.DateTimeFormat("en-US", { year: "numeric", month: "short", day: "numeric" }).format(time);
}

/** Return the line under the title: "40 games · 24 won, 16 lost". */
export function recordText(group: TrendGroup): string {
  return `${counted(group.game_count, "game", "games")} · ${String(group.win_count)} won, ${String(group.loss_count)} lost`;
}

/** Return what the page still waits for; empty when every recorded game is read. */
export function progressText(trends: GameTrends): string {
  if (trends.unread_count === 0) {
    return "";
  }
  return trends.is_waiting
    ? `${counted(trends.unread_count, "more game is", "more games are")} read once the game you are in is over.`
    : `Reading your recorded games: ${String(trends.unread_count)} more to go.`;
}

/** Return which recordings are left out, and why; empty when none is. */
export function leftOutText(leftOut: readonly LeftOutCount[]): string {
  const parts = leftOut.map((entry) => counted(entry.count, ...LEFT_OUT_WORDS[entry.reason]));
  return parts.length > 0 ? `Left out: ${parts.join(", ")}.` : "";
}
