/**
 * What the engine tells the post-game window: the last game reconstructed, and the accuracy
 * history. Mirrors `leagueasymode.game_summary` (`overlay/web/game_summary.schema.json`) and the
 * accuracy history's lines (`leagueasymode.accuracy_history`).
 */

export type Side = "ally" | "enemy";

/** What a moment of the feed is. */
export const MOMENT_KINDS = [
  "kill",
  "dragon",
  "elder",
  "baron",
  "herald",
  "voidgrubs",
  "turret",
  "inhibitor",
] as const;

export type MomentKind = (typeof MOMENT_KINDS)[number];

/** One minute's value of a series. */
export interface SummaryPoint {
  readonly minute: number;
  readonly value: number;
}

/** One moment of the feed, from the player's side. */
export interface SummaryMoment {
  readonly game_time_seconds: number;
  readonly kind: MomentKind;
  readonly side: Side;
  readonly text: string;
}

/** A minute that moved the win chance, and what happened in it. */
export interface WinSwing {
  readonly minute: number;
  readonly change: number;
  readonly moments: readonly string[];
}

/** One of the player's deaths, off the Rift, and how many were alive on each side just before it. */
export interface SummaryDeath {
  readonly died_at_seconds: number;
  readonly back_at_seconds: number;
  readonly ally_count: number;
  readonly enemy_count: number;
  /** How long the player's side had been the smaller one; null when it was not. */
  readonly outnumbered_seconds: number | null;
  readonly has_come_back_to_it: boolean;
}

/** The buildings of a base on ARAM's map, in the order they fall. */
export const FALLEN_BUILDINGS = ["outer_turret", "inhibitor_turret", "inhibitor", "nexus_turret", "nexus"] as const;

export type FallenBuilding = (typeof FALLEN_BUILDINGS)[number];

/** What it cost to stay after a big lead until they were back. */
export interface SummaryOverstay {
  /** When the overlay's box said that the time was up, and who was alive then. */
  readonly began_at_seconds: number;
  readonly ally_count: number;
  readonly enemy_count: number;
  /** How many of the player's team died soon after, the player among them, and when the last did. */
  readonly dead_count: number;
  readonly last_death_at_seconds: number;
  readonly buildings_lost: readonly FallenBuilding[];
}

/** One big lead of the player's team, and how many were alive on each side as it opened. */
export interface SummaryLead {
  readonly opened_at_seconds: number;
  readonly ally_count: number;
  readonly enemy_count: number;
  /** What the team took with it, oldest first, and when the last of these fell. */
  readonly buildings: readonly FallenBuilding[];
  readonly last_fell_at_seconds: number | null;
  readonly is_game_won: boolean;
  /** Null when the player did not stay too long after it. */
  readonly overstay: SummaryOverstay | null;
}

/** One estimator's score on the game. */
export interface SummaryScore {
  readonly estimator: string;
  readonly measure: string;
  readonly sample_count: number;
  readonly value: number;
  readonly text: string;
}

/** The game reconstructed. */
export interface GameSummary {
  readonly recording_name: string;
  readonly result: "win" | "loss" | null;
  readonly champion_name: string | null;
  readonly duration_seconds: number;
  readonly win_chance: readonly SummaryPoint[];
  readonly gold_lead_estimated: readonly SummaryPoint[];
  readonly gold_lead_true: readonly SummaryPoint[];
  readonly moments: readonly SummaryMoment[];
  readonly swings: readonly WinSwing[];
  /** Oldest first; null where they are not told, as on the Rift. */
  readonly deaths: readonly SummaryDeath[] | null;
  /** Oldest first; null where they are not told, as off the Howling Abyss. */
  readonly big_leads: readonly SummaryLead[] | null;
  readonly scores: readonly SummaryScore[];
}

/** One game of the accuracy history. */
export interface GameAccuracy {
  readonly recording_name: string;
  readonly scores: readonly SummaryScoreLine[];
}

/** One estimator's score in the accuracy history. */
export interface SummaryScoreLine {
  readonly estimator: string;
  readonly measure: string;
  readonly sample_count: number;
  readonly value: number;
}

const SIDES: ReadonlySet<string> = new Set(["ally", "enemy"]);
const RESULTS: ReadonlySet<string> = new Set(["win", "loss"]);
const KNOWN_MOMENT_KINDS: ReadonlySet<string> = new Set(MOMENT_KINDS);
const KNOWN_BUILDINGS: ReadonlySet<string> = new Set(FALLEN_BUILDINGS);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isArrayOf<Item>(value: unknown, isItem: (item: unknown) => item is Item): value is readonly Item[] {
  return Array.isArray(value) && value.every(isItem);
}

function isString(value: unknown): value is string {
  return typeof value === "string";
}

function isSummaryPoint(value: unknown): value is SummaryPoint {
  return isRecord(value) && typeof value["minute"] === "number" && typeof value["value"] === "number";
}

function isSummaryMoment(value: unknown): value is SummaryMoment {
  return (
    isRecord(value) &&
    typeof value["game_time_seconds"] === "number" &&
    typeof value["kind"] === "string" &&
    KNOWN_MOMENT_KINDS.has(value["kind"]) &&
    typeof value["side"] === "string" &&
    SIDES.has(value["side"]) &&
    typeof value["text"] === "string"
  );
}

function isWinSwing(value: unknown): value is WinSwing {
  return (
    isRecord(value) &&
    typeof value["minute"] === "number" &&
    typeof value["change"] === "number" &&
    isArrayOf(value["moments"], isString)
  );
}

function isSummaryDeath(value: unknown): value is SummaryDeath {
  return (
    isRecord(value) &&
    typeof value["died_at_seconds"] === "number" &&
    typeof value["back_at_seconds"] === "number" &&
    typeof value["ally_count"] === "number" &&
    typeof value["enemy_count"] === "number" &&
    (value["outnumbered_seconds"] === null || typeof value["outnumbered_seconds"] === "number") &&
    typeof value["has_come_back_to_it"] === "boolean"
  );
}

function isFallenBuilding(value: unknown): value is FallenBuilding {
  return typeof value === "string" && KNOWN_BUILDINGS.has(value);
}

function isSummaryOverstay(value: unknown): value is SummaryOverstay {
  return (
    isRecord(value) &&
    typeof value["began_at_seconds"] === "number" &&
    typeof value["ally_count"] === "number" &&
    typeof value["enemy_count"] === "number" &&
    typeof value["dead_count"] === "number" &&
    typeof value["last_death_at_seconds"] === "number" &&
    isArrayOf(value["buildings_lost"], isFallenBuilding)
  );
}

function isSummaryLead(value: unknown): value is SummaryLead {
  return (
    isRecord(value) &&
    typeof value["opened_at_seconds"] === "number" &&
    typeof value["ally_count"] === "number" &&
    typeof value["enemy_count"] === "number" &&
    isArrayOf(value["buildings"], isFallenBuilding) &&
    (value["last_fell_at_seconds"] === null || typeof value["last_fell_at_seconds"] === "number") &&
    typeof value["is_game_won"] === "boolean" &&
    (value["overstay"] === null || isSummaryOverstay(value["overstay"]))
  );
}

function isScoreLine(value: unknown): value is SummaryScoreLine {
  return (
    isRecord(value) &&
    typeof value["estimator"] === "string" &&
    typeof value["measure"] === "string" &&
    typeof value["sample_count"] === "number" &&
    typeof value["value"] === "number"
  );
}

function isSummaryScore(value: unknown): value is SummaryScore {
  return isScoreLine(value) && isRecord(value) && typeof value["text"] === "string";
}

/** Return whether a value is the last game's summary as the engine sends it. */
export function isGameSummary(value: unknown): value is GameSummary {
  if (!isRecord(value)) {
    return false;
  }
  const result = value["result"];
  const championName = value["champion_name"];
  return (
    typeof value["recording_name"] === "string" &&
    (result === null || (typeof result === "string" && RESULTS.has(result))) &&
    (championName === null || typeof championName === "string") &&
    typeof value["duration_seconds"] === "number" &&
    isArrayOf(value["win_chance"], isSummaryPoint) &&
    isArrayOf(value["gold_lead_estimated"], isSummaryPoint) &&
    isArrayOf(value["gold_lead_true"], isSummaryPoint) &&
    isArrayOf(value["moments"], isSummaryMoment) &&
    isArrayOf(value["swings"], isWinSwing) &&
    (value["deaths"] === null || isArrayOf(value["deaths"], isSummaryDeath)) &&
    (value["big_leads"] === null || isArrayOf(value["big_leads"], isSummaryLead)) &&
    isArrayOf(value["scores"], isSummaryScore)
  );
}

function isGameAccuracy(value: unknown): value is GameAccuracy {
  return isRecord(value) && typeof value["recording_name"] === "string" && isArrayOf(value["scores"], isScoreLine);
}

/** Return the games of the accuracy history as the engine sends them; none when unreadable. */
export function accuracyGamesOf(value: unknown): readonly GameAccuracy[] {
  return isRecord(value) && isArrayOf(value["games"], isGameAccuracy) ? value["games"] : [];
}
