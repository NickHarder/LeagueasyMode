/**
 * What the engine sends the overlay: the TypeScript side of `src/leagueasymode/overlay_state.py`.
 *
 * `overlay/web/overlay_state.schema.json` is that contract's JSON Schema, which a Python test keeps
 * current; `tests/test_widget_contracts.py` holds this file's types to it. It reads them as text, one
 * field a line.
 */

export type DragonObjective = "dragon" | "elder_dragon";
export type DragonStatus = "not_spawned" | "respawning" | "alive";
export type Side = "ally" | "enemy";

/** The next dragon or Elder Dragon: when it spawns, and the race for the soul. */
export interface DragonTimer {
  readonly objective: DragonObjective;
  readonly status: DragonStatus;
  readonly spawns_at_game_time_seconds: number;
  readonly ally_dragon_count: number;
  readonly enemy_dragon_count: number;
  readonly soul_type: string | null;
  readonly soul_holder: Side | null;
}

export type EpicObjective = "baron" | "rift_herald" | "voidgrubs";
export type ObjectiveStatus = "not_spawned" | "respawning" | "alive" | "gone";
export type Lane = "top" | "mid" | "bot";

/** The next spawn of an epic monster other than the dragons. */
export interface ObjectiveTimer {
  readonly objective: EpicObjective;
  readonly status: ObjectiveStatus;
  readonly spawns_at_game_time_seconds: number | null;
  readonly is_rule_verified: boolean;
}

/** A team's Baron or Elder buff, and when it runs out. */
export interface BuffTimer {
  readonly buff: "baron" | "elder";
  readonly holder: Side;
  readonly ends_at_game_time_seconds: number;
}

/** A destroyed inhibitor, and when it comes back; unverified where the map's respawn time is unconfirmed. */
export interface InhibitorTimer {
  readonly side: Side;
  readonly lane: Lane;
  readonly respawns_at_game_time_seconds: number;
  readonly is_rule_verified: boolean;
}

/** One side's lane that has lost a turret: how many, and whether its inhibitor is open. Exact. */
export interface LaneStructures {
  readonly side: Side;
  readonly lane: Lane;
  readonly turrets_down: number;
  readonly is_inhibitor_exposed: boolean;
}

/**
 * What still stands of one side's base on the Howling Abyss, ARAM's map, and what the other team can
 * hit next. Exact.
 */
export interface HowlingAbyssBase {
  readonly side: Side;
  readonly next_building: "outer_turret" | "inhibitor_turret" | "inhibitor" | "nexus_turret" | "nexus";
  readonly nexus_turrets_standing: number;
}

/**
 * A player's combat stats: exact for the player on this machine, from the game; for the others an
 * estimate from the champion's base stats, level and items, without runes, passives or buffs.
 */
export interface CombatStats {
  readonly source: "exact" | "estimate";
  readonly health: number;
  readonly armor: number;
  readonly magic_resist: number;
  readonly attack_damage: number;
  readonly ability_power: number;
  readonly attack_speed: number;
  readonly move_speed: number;
}

/** A player's rank in one ranked queue this season. */
export interface RankedStanding {
  readonly queue: "solo" | "flex";
  readonly tier: string;
  readonly division: string;
  readonly league_points: number;
  readonly wins: number;
  readonly losses: number;
}

/** What a player's record says before the game: rank, recent form, and the champion and role. */
export interface PlayerIntel {
  readonly ranked: RankedStanding | null;
  readonly recent_game_count: number;
  readonly recent_win_count: number;
  readonly streak: number;
  readonly champion_game_count: number;
  readonly champion_win_count: number;
  readonly usual_position: string;
  readonly is_off_role: boolean;
  /** A likely jungler's usual first camp: blue or red buff, the half of the map that is this game. */
  readonly jungle_start_side: "blue" | "red" | null;
  readonly jungle_start_half: "top" | "bot" | null;
  /** How many of their recent jungle games read started there, of how many. */
  readonly jungle_start_count: number;
  readonly jungle_start_games: number;
  /** Where a likely jungler usually is at 4:00, after their first clear, of how many games. */
  readonly four_minute_half: "top" | "mid" | "bot" | null;
  readonly four_minute_count: number;
  readonly four_minute_games: number;
  /** How many champions their recent games were on, and whether this one is their main or all. */
  readonly champion_pool_size: number;
  readonly is_main_champion: boolean;
  readonly is_one_trick: boolean;
  /** Their usual creep score and gold at 10:00 in this game's position, of how many games. */
  readonly ten_minute_creep_score: number | null;
  readonly ten_minute_gold: number | null;
  readonly ten_minute_games: number;
}

/**
 * How many of their recent games in this game's mode a player won, off the Rift: in an ARAM:
 * Mayhem, of those in ARAM: Mayhem, whichever of its queues, and no other.
 */
export interface QueueRecord {
  readonly recent_game_count: number;
  readonly recent_win_count: number;
}

/** A spell the player marked an enemy as having used, and when it is back: an estimate. */
export interface CooldownTimer {
  readonly cooldown_id: string;
  readonly champion_name: string;
  readonly spell: "flash" | "summoner" | "ultimate";
  readonly spell_name: string;
  /** Which of `/spell-pictures/` it has; null for an ultimate. */
  readonly picture_id: string | null;
  /** What stands for it without a picture. */
  readonly label: string;
  readonly marked_at_game_time_seconds: number;
  readonly ready_at_game_time_seconds: number;
}

/**
 * A player's gold: earned this game and unspent. Exact for the player on this machine; for the
 * others an estimate, each amount with a band that holds the truth about 4 times in 5.
 */
export interface GoldEstimate {
  readonly source: "exact" | "estimate";
  readonly total_gold: number;
  readonly unspent_gold: number;
  /** Half the width of the band of the gold earned, and of the gold unspent. */
  readonly band_gold: number;
  readonly unspent_band_gold: number;
}

/**
 * How far a player is to their next level, and when they reach the next of 6, 11 and 16: an
 * estimate for every player, with a band that holds the truth about 4 times in 5.
 */
export interface LevelEstimate {
  readonly experience: number;
  readonly band_experience: number;
  readonly progress_to_next_level: number | null;
  readonly next_power_level: number | null;
  readonly power_level_at_game_time_seconds: number | null;
  readonly power_level_band_seconds: number | null;
}

/** A player's last trip to base: when they shopped, and when they are back where they play. */
export interface BackEstimate {
  readonly shopped_at_game_time_seconds: number;
  readonly returns_at_game_time_seconds: number;
}

/** A player's likely next finished item, what it still costs them, and when they can buy it. */
export interface NextItemEstimate {
  readonly item_id: number;
  readonly item_name: string;
  readonly likelihood: number;
  readonly remaining_gold: number;
  readonly chance_to_afford: number | null;
  readonly affordable_at_game_time_seconds: number | null;
}

/** A moment a player's place was known, or nearly: what pinned it, when, and where. */
export interface PositionClue {
  readonly kind: "fountain" | "objective" | "turret" | "lane" | "jungle";
  readonly game_time_seconds: number;
  readonly place: string;
  readonly point_name: string | null;
  readonly region: string;
}

/** The chance a player is in one region of the map, with the region in words. */
export interface RegionChance {
  readonly region: string;
  readonly label: string;
  readonly chance: number;
  readonly x_position: number;
  readonly y_position: number;
}

/** Where a player likely is now, and how soon they could be in each lane: an estimate. */
export interface PositionEstimate {
  readonly regions: readonly RegionChance[];
  readonly away_chance: number;
  readonly unseen_seconds: number | null;
  readonly reach_top_seconds: number;
  readonly reach_mid_seconds: number;
  readonly reach_bot_seconds: number;
}

/** One of an enemy's summoner spells, as the button that marks it shows it. */
export interface SpellToMark {
  readonly name: string;
  /** Which of `/spell-pictures/` it has; null without one. */
  readonly picture_id: string | null;
}

/** One player as the scoreboard shows them: side, role, level, and when they are back. */
export interface PlayerCard {
  readonly champion_name: string;
  readonly side: Side;
  readonly is_you: boolean;
  // On the owner's friends list (phase 11.5).
  readonly is_friend: boolean;
  readonly position: string;
  readonly role: string;
  readonly role_confidence: "given" | "likely" | "guess" | "unknown";
  readonly level: number;
  readonly is_dead: boolean;
  /** Set from the kill on, so also while Karthus, Sion or Kog'Maw acts on and `is_dead` is false. */
  readonly respawns_at_game_time_seconds: number | null;
  readonly item_gold: number | null;
  readonly finished_item_names: readonly string[];
  readonly combat_stats: CombatStats | null;
  readonly intel: PlayerIntel | null;
  /** Off the Rift: their recent games in this game's mode; null on it, or while not known. */
  readonly queue_record: QueueRecord | null;
  readonly gold: GoldEstimate | null;
  readonly level_estimate: LevelEstimate | null;
  readonly last_back: BackEstimate | null;
  readonly next_item: NextItemEstimate | null;
  readonly last_clue: PositionClue | null;
  readonly location: PositionEstimate | null;
  /** For an enemy: how long since the team last saw them, and whether they are taken to be in sight. */
  readonly seen_seconds_ago: number | null;
  readonly is_seen: boolean;
  /** For an enemy: their place in the enemy strip, from 1, as a mark counts it. */
  readonly enemy_slot: number | null;
  /** For an enemy: the spells a "flash" and a "summoner" mark name, in that order. */
  readonly marked_spells: readonly SpellToMark[];
  /** Their ultimate's rank from their level: 0 before it is learned; null while not known. */
  readonly ultimate_rank: number | null;
  /** Whether their level gives them their ultimate; not whether it is ready, which is not known. */
  readonly has_learned_ultimate: boolean;
  /** A laner likely away from their lane, whom "jungler and roamers only" keeps on the minimap. */
  readonly is_roaming: boolean;
}

/** What each team's items are worth: gold earned and spent, not gold in hand. */
export interface TeamItemGold {
  readonly ally_item_gold: number;
  readonly enemy_item_gold: number;
}

/** What each team has earned this game: estimated, but for the player's own gold. */
export interface TeamGold {
  readonly ally_total_gold: number;
  readonly enemy_total_gold: number;
  readonly lead_band_gold: number;
}

/** More of the enemy team is dead than of the player's, until the respawn that evens it. */
export interface NumbersWindow {
  readonly ally_dead_count: number;
  readonly enemy_dead_count: number;
  readonly ends_at_game_time_seconds: number;
  /** When each dead enemy is back, soonest first. */
  readonly enemies_back_at_game_time_seconds: readonly number[];
}

export type CalloutKind =
  | "numbers_window"
  | "level_spike"
  | "level_soon"
  | "objective_soon"
  | "item_spike"
  | "item_soon"
  | "cooldown_ready"
  | "went_back"
  | "missing"
  | "jungle_start"
  | "jungle_four_minutes"
  | "one_trick"
  | "inhibitor_open"
  | "suggestion"
  | "moment"
  | "team_call";

/** A short notice shown for a few seconds when something happens; never an instruction. */
export interface Callout {
  readonly callout_id: string;
  readonly kind: CalloutKind;
  readonly text: string;
  readonly shown_until_game_time_seconds: number;
}

/** A jungle camp a jungler likely cleared, and when it is back: an estimate. */
export interface CampTimer {
  readonly camp: string;
  readonly label: string;
  readonly cleared_by: Side;
  readonly respawns_at_game_time_seconds: number;
  readonly x_position: number;
  readonly y_position: number;
}

/** A jungler's likely clear: the camps lately, and their likely next camp. */
export interface JunglePath {
  readonly champion_name: string;
  readonly side: Side;
  readonly recent_camps: readonly string[];
  readonly last_cleared_at_game_time_seconds: number | null;
  readonly next_camp: string | null;
  readonly next_camp_at_game_time_seconds: number | null;
}

/** Where a player's control ward likely is: placed when their count dropped, where they were. */
export interface WardEstimate {
  readonly champion_name: string;
  readonly side: Side;
  readonly placed_at_game_time_seconds: number;
  readonly region: string;
  readonly label: string;
  readonly chance: number;
  readonly x_position: number;
  readonly y_position: number;
}

/** Where League draws its minimap, from League's own settings. */
export interface MinimapLayout {
  readonly scale: number;
  readonly is_flipped: boolean;
}

/** An even fight now, every living player at full health: an estimate. */
export interface FightEstimate {
  readonly ally_chance: number;
  readonly ally_fighters: number;
  readonly enemy_fighters: number;
  readonly ally_physical_share: number;
  readonly enemy_physical_share: number;
}

/** A monster up or soon: how long the player's team takes, and whether the enemy can come. */
export interface ObjectiveContest {
  readonly objective: "dragon" | "elder_dragon" | "baron";
  readonly kill_seconds: number;
  readonly ally_fighters: number;
  readonly contest_chance: number;
  readonly likeliest_contester: string | null;
  readonly likeliest_chance: number;
}

/** What a hundred gold of one defensive stat buys the player now, against the enemy's damage. */
export interface DefenseValue {
  readonly stat: "armor" | "magic_resist" | "health";
  readonly effective_health_per_hundred_gold: number;
}

/** The enemy in the player's role, and their usual creep score and gold at 10:00 in it. */
export interface LaneOpponent {
  readonly champion_name: string;
  readonly ten_minute_creep_score: number;
  readonly ten_minute_gold: number;
  readonly ten_minute_games: number;
}

/** Facts about the player's build and pace, from their own exact numbers. */
export interface YouPanel {
  readonly defenses: readonly DefenseValue[];
  readonly enemy_physical_share: number | null;
  readonly unspent_gold: number;
  readonly holding_gold_seconds: number | null;
  readonly creep_score_per_minute: number | null;
  readonly usual_creep_score_per_minute: number | null;
  /** Before 10:00, the player's lane opponent; null when not known. */
  readonly lane_opponent: LaneOpponent | null;
}

/** One thing moving the win chance, from the player's side: above 0 for their team. */
export interface WinReason {
  readonly label: string;
  readonly effect: number;
}

/** The chance the player's team wins, and the two things moving it most: an estimate. */
export interface WinChance {
  readonly ally_chance: number;
  readonly reasons: readonly WinReason[];
}

/** What the player chose to see, from the settings page; everything shows by default. */
export interface OverlayPreferences {
  readonly show_win_chance: boolean;
  readonly show_fight_chance: boolean;
  readonly show_contests: boolean;
  readonly show_you_panel: boolean;
  readonly show_minimap: boolean;
  readonly show_enemy_estimates: boolean;
  readonly show_callouts: boolean;
  readonly show_suggestions: boolean;
  readonly show_moments: boolean;
  readonly show_team_calls: boolean;
  readonly speak_callouts: boolean;
  readonly click_to_mark: boolean;
  readonly minimap_roamers_only: boolean;
  readonly detailed_enemy_rows: boolean;
  readonly details_on_hold: boolean;
  readonly show_experimental_estimates: boolean;
  readonly show_ultimate_count: boolean;
}

/** The preferences' names, in the settings page's order. */
export const PREFERENCE_NAMES = [
  "show_win_chance",
  "show_fight_chance",
  "show_contests",
  "show_you_panel",
  "show_minimap",
  "show_enemy_estimates",
  "show_callouts",
  "show_suggestions",
  "show_moments",
  "show_team_calls",
  "speak_callouts",
  "click_to_mark",
  "minimap_roamers_only",
  "detailed_enemy_rows",
  "details_on_hold",
  "show_experimental_estimates",
  "show_ultimate_count",
] as const satisfies readonly (keyof OverlayPreferences)[];

/** The widgets the player can move; the minimap layer stays over League's minimap. */
export const MOVABLE_WIDGETS = ["objective_strip", "callouts", "enemy_strip", "you_panel", "overview"] as const;

export type MovableWidget = (typeof MOVABLE_WIDGETS)[number];

/** How far the player moved a widget, as shares of the overlay's width and height. */
export interface WidgetOffset {
  readonly x_share: number;
  readonly y_share: number;
}

/** A widget's size as a share of its usual size: 60% to 160%. */
export const MIN_WIDGET_SCALE = 0.6;
export const MAX_WIDGET_SCALE = 1.6;

/** The minimap layer's fit: half to one and a half times League's size, nudged a tenth at most. */
export const MIN_MINIMAP_FIT_SCALE = 0.5;
export const MAX_MINIMAP_FIT_SCALE = 1.5;
export const MAX_MINIMAP_NUDGE_SHARE = 0.1;

/** How the player fitted the minimap layer to League's minimap. */
export interface MinimapFit {
  readonly scale: number;
  readonly x_share: number;
  readonly y_share: number;
}

/** Where the player moved the widgets and how big they made them; a widget not named is as usual. */
export interface OverlayLayout {
  readonly offsets: Readonly<Partial<Record<MovableWidget, WidgetOffset>>>;
  readonly scales: Readonly<Partial<Record<MovableWidget, number>>>;
  readonly minimap_fit: MinimapFit;
  readonly opacity: number;
  readonly hidden: readonly MovableWidget[];
}

/** The widgets' background opacity: 40% to 100%. */
export const MIN_OVERLAY_OPACITY = 0.4;

/** Everything the overlay shows at one moment. */
export interface OverlayState {
  readonly is_game_running: boolean;
  // False on ARAM, its Mayhem, Arena and any other map: the Rift's widgets and minimap then hide.
  readonly is_summoners_rift: boolean;
  readonly game_time_seconds: number | null;
  readonly dragon: DragonTimer | null;
  readonly objectives: readonly ObjectiveTimer[];
  readonly buffs: readonly BuffTimer[];
  readonly inhibitors: readonly InhibitorTimer[];
  readonly structures: readonly LaneStructures[];
  readonly howling_abyss_bases: readonly HowlingAbyssBase[];
  readonly players: readonly PlayerCard[];
  readonly numbers_window: NumbersWindow | null;
  readonly team_item_gold: TeamItemGold | null;
  readonly team_gold: TeamGold | null;
  readonly cooldowns: readonly CooldownTimer[];
  readonly jungle_paths: readonly JunglePath[];
  readonly camp_timers: readonly CampTimer[];
  readonly control_wards: readonly WardEstimate[];
  readonly minimap: MinimapLayout | null;
  readonly win_chance: WinChance | null;
  readonly fight: FightEstimate | null;
  readonly contests: readonly ObjectiveContest[];
  readonly you: YouPanel | null;
  readonly preferences: OverlayPreferences;
  readonly layout: OverlayLayout;
  readonly callouts: readonly Callout[];
}

const DRAGON_OBJECTIVES: ReadonlySet<string> = new Set(["dragon", "elder_dragon"]);
const DRAGON_STATUSES: ReadonlySet<string> = new Set(["not_spawned", "respawning", "alive"]);
const SIDES: ReadonlySet<string> = new Set(["ally", "enemy"]);
const HOWLING_ABYSS_BUILDINGS: ReadonlySet<string> = new Set([
  "outer_turret",
  "inhibitor_turret",
  "inhibitor",
  "nexus_turret",
  "nexus",
]);
const EPIC_OBJECTIVES: ReadonlySet<string> = new Set(["baron", "rift_herald", "voidgrubs"]);
const OBJECTIVE_STATUSES: ReadonlySet<string> = new Set(["not_spawned", "respawning", "alive", "gone"]);
const BUFFS: ReadonlySet<string> = new Set(["baron", "elder"]);
const LANES: ReadonlySet<string> = new Set(["top", "mid", "bot"]);
const ROLE_CONFIDENCES: ReadonlySet<string> = new Set(["given", "likely", "guess", "unknown"]);
const CALLOUT_KINDS: ReadonlySet<string> = new Set([
  "numbers_window",
  "level_spike",
  "level_soon",
  "objective_soon",
  "item_spike",
  "item_soon",
  "cooldown_ready",
  "went_back",
  "missing",
  "jungle_start",
  "jungle_four_minutes",
  "one_trick",
  "inhibitor_open",
  "suggestion",
  "moment",
  "team_call",
]);
const START_SIDES: ReadonlySet<string> = new Set(["blue", "red"]);
const MAP_HALVES: ReadonlySet<string> = new Set(["top", "bot"]);
const FOUR_MINUTE_HALVES: ReadonlySet<string> = new Set(["top", "mid", "bot"]);
const MARKED_SPELLS: ReadonlySet<string> = new Set(["flash", "summoner", "ultimate"]);

/** Return whether a value is a plain object, so that its fields can be read. */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Return whether a value is a number or null. */
function isNumberOrNull(value: unknown): value is number | null {
  return value === null || typeof value === "number";
}

/** Return whether a value is a dragon timer as the engine sends it. */
export function isDragonTimer(value: unknown): value is DragonTimer {
  if (!isRecord(value)) {
    return false;
  }
  const objective = value["objective"];
  const status = value["status"];
  const soulType = value["soul_type"];
  const soulHolder = value["soul_holder"];
  return (
    typeof objective === "string" &&
    DRAGON_OBJECTIVES.has(objective) &&
    typeof status === "string" &&
    DRAGON_STATUSES.has(status) &&
    typeof value["spawns_at_game_time_seconds"] === "number" &&
    typeof value["ally_dragon_count"] === "number" &&
    typeof value["enemy_dragon_count"] === "number" &&
    (soulType === null || typeof soulType === "string") &&
    (soulHolder === null || (typeof soulHolder === "string" && SIDES.has(soulHolder)))
  );
}

/** Return whether a value is a string from a known set. */
function isOneOf(value: unknown, allowed: ReadonlySet<string>): value is string {
  return typeof value === "string" && allowed.has(value);
}

/** Return whether a value is an array whose every item passes a check. */
function isArrayOf<Item>(value: unknown, isItem: (item: unknown) => item is Item): value is readonly Item[] {
  return Array.isArray(value) && value.every((item: unknown) => isItem(item));
}

/** Return whether a value is an epic monster's timer as the engine sends it. */
export function isObjectiveTimer(value: unknown): value is ObjectiveTimer {
  return (
    isRecord(value) &&
    isOneOf(value["objective"], EPIC_OBJECTIVES) &&
    isOneOf(value["status"], OBJECTIVE_STATUSES) &&
    isNumberOrNull(value["spawns_at_game_time_seconds"]) &&
    typeof value["is_rule_verified"] === "boolean"
  );
}

/** Return whether a value is a buff's timer as the engine sends it. */
export function isBuffTimer(value: unknown): value is BuffTimer {
  return (
    isRecord(value) &&
    isOneOf(value["buff"], BUFFS) &&
    isOneOf(value["holder"], SIDES) &&
    typeof value["ends_at_game_time_seconds"] === "number"
  );
}

/** Return whether a value is an inhibitor's timer as the engine sends it. */
export function isInhibitorTimer(value: unknown): value is InhibitorTimer {
  return (
    isRecord(value) &&
    isOneOf(value["side"], SIDES) &&
    isOneOf(value["lane"], LANES) &&
    typeof value["respawns_at_game_time_seconds"] === "number" &&
    typeof value["is_rule_verified"] === "boolean"
  );
}

function isLaneStructures(value: unknown): value is LaneStructures {
  return (
    isRecord(value) &&
    isOneOf(value["side"], SIDES) &&
    isOneOf(value["lane"], LANES) &&
    typeof value["turrets_down"] === "number" &&
    typeof value["is_inhibitor_exposed"] === "boolean"
  );
}

function isHowlingAbyssBase(value: unknown): value is HowlingAbyssBase {
  return (
    isRecord(value) &&
    isOneOf(value["side"], SIDES) &&
    isOneOf(value["next_building"], HOWLING_ABYSS_BUILDINGS) &&
    typeof value["nexus_turrets_standing"] === "number"
  );
}

const COMBAT_STAT_NAMES = [
  "health",
  "armor",
  "magic_resist",
  "attack_damage",
  "ability_power",
  "attack_speed",
  "move_speed",
] as const;
const COMBAT_STAT_SOURCES: ReadonlySet<string> = new Set(["exact", "estimate"]);

/** Return whether a value is a player's combat stats as the engine sends them. */
export function isCombatStats(value: unknown): value is CombatStats {
  return (
    isRecord(value) &&
    isOneOf(value["source"], COMBAT_STAT_SOURCES) &&
    COMBAT_STAT_NAMES.every((statName) => typeof value[statName] === "number")
  );
}

const RANKED_QUEUES: ReadonlySet<string> = new Set(["solo", "flex"]);

/** Return whether a value is a player's rank as the engine sends it. */
export function isRankedStanding(value: unknown): value is RankedStanding {
  return (
    isRecord(value) &&
    isOneOf(value["queue"], RANKED_QUEUES) &&
    typeof value["tier"] === "string" &&
    typeof value["division"] === "string" &&
    typeof value["league_points"] === "number" &&
    typeof value["wins"] === "number" &&
    typeof value["losses"] === "number"
  );
}

/** Return whether a value is a player's intel as the engine sends it. */
export function isPlayerIntel(value: unknown): value is PlayerIntel {
  return (
    isRecord(value) &&
    (value["ranked"] === null || isRankedStanding(value["ranked"])) &&
    typeof value["recent_game_count"] === "number" &&
    typeof value["recent_win_count"] === "number" &&
    typeof value["streak"] === "number" &&
    typeof value["champion_game_count"] === "number" &&
    typeof value["champion_win_count"] === "number" &&
    typeof value["usual_position"] === "string" &&
    typeof value["is_off_role"] === "boolean" &&
    (value["jungle_start_side"] === null || isOneOf(value["jungle_start_side"], START_SIDES)) &&
    (value["jungle_start_half"] === null || isOneOf(value["jungle_start_half"], MAP_HALVES)) &&
    typeof value["jungle_start_count"] === "number" &&
    typeof value["jungle_start_games"] === "number" &&
    (value["four_minute_half"] === null || isOneOf(value["four_minute_half"], FOUR_MINUTE_HALVES)) &&
    typeof value["four_minute_count"] === "number" &&
    typeof value["four_minute_games"] === "number" &&
    typeof value["champion_pool_size"] === "number" &&
    typeof value["is_main_champion"] === "boolean" &&
    typeof value["is_one_trick"] === "boolean" &&
    isNumberOrNull(value["ten_minute_creep_score"]) &&
    isNumberOrNull(value["ten_minute_gold"]) &&
    typeof value["ten_minute_games"] === "number"
  );
}

/** Return whether a value is a player's record in this game's mode as the engine sends it. */
export function isQueueRecord(value: unknown): value is QueueRecord {
  return (
    isRecord(value) &&
    typeof value["recent_game_count"] === "number" &&
    typeof value["recent_win_count"] === "number"
  );
}

/** Return whether a value is a player's gold as the engine sends it. */
export function isGoldEstimate(value: unknown): value is GoldEstimate {
  return (
    isRecord(value) &&
    isOneOf(value["source"], COMBAT_STAT_SOURCES) &&
    typeof value["total_gold"] === "number" &&
    typeof value["unspent_gold"] === "number" &&
    typeof value["band_gold"] === "number" &&
    typeof value["unspent_band_gold"] === "number"
  );
}

/** Return whether a value is a player's experience as the engine sends it. */
export function isLevelEstimate(value: unknown): value is LevelEstimate {
  return (
    isRecord(value) &&
    typeof value["experience"] === "number" &&
    typeof value["band_experience"] === "number" &&
    isNumberOrNull(value["progress_to_next_level"]) &&
    isNumberOrNull(value["next_power_level"]) &&
    isNumberOrNull(value["power_level_at_game_time_seconds"]) &&
    isNumberOrNull(value["power_level_band_seconds"])
  );
}

/** Return whether a value is a player's last trip to base as the engine sends it. */
export function isBackEstimate(value: unknown): value is BackEstimate {
  return (
    isRecord(value) &&
    typeof value["shopped_at_game_time_seconds"] === "number" &&
    typeof value["returns_at_game_time_seconds"] === "number"
  );
}

/** Return whether a value is a player's next item as the engine sends it. */
export function isNextItemEstimate(value: unknown): value is NextItemEstimate {
  return (
    isRecord(value) &&
    typeof value["item_id"] === "number" &&
    typeof value["item_name"] === "string" &&
    typeof value["likelihood"] === "number" &&
    typeof value["remaining_gold"] === "number" &&
    isNumberOrNull(value["chance_to_afford"]) &&
    isNumberOrNull(value["affordable_at_game_time_seconds"])
  );
}

const CLUE_KINDS: ReadonlySet<string> = new Set(["fountain", "objective", "turret", "lane", "jungle"]);

/** Return whether a value is a clue to a player's place as the engine sends it. */
export function isPositionClue(value: unknown): value is PositionClue {
  return (
    isRecord(value) &&
    isOneOf(value["kind"], CLUE_KINDS) &&
    typeof value["game_time_seconds"] === "number" &&
    typeof value["place"] === "string" &&
    (value["point_name"] === null || typeof value["point_name"] === "string") &&
    typeof value["region"] === "string"
  );
}

/** Return whether a value is a region's chance as the engine sends it. */
export function isRegionChance(value: unknown): value is RegionChance {
  return (
    isRecord(value) &&
    typeof value["region"] === "string" &&
    typeof value["label"] === "string" &&
    typeof value["chance"] === "number" &&
    typeof value["x_position"] === "number" &&
    typeof value["y_position"] === "number"
  );
}

/** Return whether a value is a player's position as the engine sends it. */
export function isPositionEstimate(value: unknown): value is PositionEstimate {
  return (
    isRecord(value) &&
    isArrayOf(value["regions"], isRegionChance) &&
    typeof value["away_chance"] === "number" &&
    isNumberOrNull(value["unseen_seconds"]) &&
    typeof value["reach_top_seconds"] === "number" &&
    typeof value["reach_mid_seconds"] === "number" &&
    typeof value["reach_bot_seconds"] === "number"
  );
}

/** Return whether a value names a picture, or none. */
function isPictureId(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

/** Return whether a value is a spell to mark as the engine sends it. */
function isSpellToMark(value: unknown): value is SpellToMark {
  return isRecord(value) && typeof value["name"] === "string" && isPictureId(value["picture_id"]);
}

/** Return whether a value is a player's card as the engine sends it. */
export function isPlayerCard(value: unknown): value is PlayerCard {
  return (
    isRecord(value) &&
    typeof value["champion_name"] === "string" &&
    isOneOf(value["side"], SIDES) &&
    typeof value["is_you"] === "boolean" &&
    typeof value["is_friend"] === "boolean" &&
    typeof value["position"] === "string" &&
    typeof value["role"] === "string" &&
    isOneOf(value["role_confidence"], ROLE_CONFIDENCES) &&
    typeof value["level"] === "number" &&
    typeof value["is_dead"] === "boolean" &&
    isNumberOrNull(value["respawns_at_game_time_seconds"]) &&
    isNumberOrNull(value["item_gold"]) &&
    isArrayOf(value["finished_item_names"], (name: unknown): name is string => typeof name === "string") &&
    (value["combat_stats"] === null || isCombatStats(value["combat_stats"])) &&
    (value["intel"] === null || isPlayerIntel(value["intel"])) &&
    (value["queue_record"] === null || isQueueRecord(value["queue_record"])) &&
    (value["gold"] === null || isGoldEstimate(value["gold"])) &&
    (value["level_estimate"] === null || isLevelEstimate(value["level_estimate"])) &&
    (value["last_back"] === null || isBackEstimate(value["last_back"])) &&
    (value["next_item"] === null || isNextItemEstimate(value["next_item"])) &&
    (value["last_clue"] === null || isPositionClue(value["last_clue"])) &&
    (value["location"] === null || isPositionEstimate(value["location"])) &&
    isNumberOrNull(value["seen_seconds_ago"]) &&
    typeof value["is_seen"] === "boolean" &&
    isNumberOrNull(value["enemy_slot"]) &&
    isArrayOf(value["marked_spells"], isSpellToMark) &&
    isNumberOrNull(value["ultimate_rank"]) &&
    typeof value["has_learned_ultimate"] === "boolean" &&
    typeof value["is_roaming"] === "boolean"
  );
}

/** Return whether a value is each team's item gold as the engine sends it. */
export function isTeamItemGold(value: unknown): value is TeamItemGold {
  return (
    isRecord(value) &&
    typeof value["ally_item_gold"] === "number" &&
    typeof value["enemy_item_gold"] === "number"
  );
}

/** Return whether a value is each team's gold as the engine sends it. */
export function isTeamGold(value: unknown): value is TeamGold {
  return (
    isRecord(value) &&
    typeof value["ally_total_gold"] === "number" &&
    typeof value["enemy_total_gold"] === "number" &&
    typeof value["lead_band_gold"] === "number"
  );
}

/** Return whether a value is a numbers window as the engine sends it. */
export function isNumbersWindow(value: unknown): value is NumbersWindow {
  return (
    isRecord(value) &&
    typeof value["ally_dead_count"] === "number" &&
    typeof value["enemy_dead_count"] === "number" &&
    typeof value["ends_at_game_time_seconds"] === "number" &&
    isArrayOf(value["enemies_back_at_game_time_seconds"], (item) => typeof item === "number")
  );
}

/** Return whether a value is a callout as the engine sends it. */
export function isCallout(value: unknown): value is Callout {
  return (
    isRecord(value) &&
    typeof value["callout_id"] === "string" &&
    isOneOf(value["kind"], CALLOUT_KINDS) &&
    typeof value["text"] === "string" &&
    typeof value["shown_until_game_time_seconds"] === "number"
  );
}

/** Return whether a value is a marked cooldown as the engine sends it. */
export function isCooldownTimer(value: unknown): value is CooldownTimer {
  return (
    isRecord(value) &&
    typeof value["cooldown_id"] === "string" &&
    typeof value["champion_name"] === "string" &&
    isOneOf(value["spell"], MARKED_SPELLS) &&
    typeof value["spell_name"] === "string" &&
    isPictureId(value["picture_id"]) &&
    typeof value["label"] === "string" &&
    typeof value["marked_at_game_time_seconds"] === "number" &&
    typeof value["ready_at_game_time_seconds"] === "number"
  );
}

/** Return whether a value is a camp's timer as the engine sends it. */
export function isCampTimer(value: unknown): value is CampTimer {
  return (
    isRecord(value) &&
    typeof value["camp"] === "string" &&
    typeof value["label"] === "string" &&
    isOneOf(value["cleared_by"], SIDES) &&
    typeof value["respawns_at_game_time_seconds"] === "number" &&
    typeof value["x_position"] === "number" &&
    typeof value["y_position"] === "number"
  );
}

/** Return whether a value is a jungler's path as the engine sends it. */
export function isJunglePath(value: unknown): value is JunglePath {
  return (
    isRecord(value) &&
    typeof value["champion_name"] === "string" &&
    isOneOf(value["side"], SIDES) &&
    isArrayOf(value["recent_camps"], (camp: unknown): camp is string => typeof camp === "string") &&
    isNumberOrNull(value["last_cleared_at_game_time_seconds"]) &&
    (value["next_camp"] === null || typeof value["next_camp"] === "string") &&
    isNumberOrNull(value["next_camp_at_game_time_seconds"])
  );
}

/** Return whether a value is a control ward's estimate as the engine sends it. */
export function isWardEstimate(value: unknown): value is WardEstimate {
  return (
    isRecord(value) &&
    typeof value["champion_name"] === "string" &&
    isOneOf(value["side"], SIDES) &&
    typeof value["placed_at_game_time_seconds"] === "number" &&
    typeof value["region"] === "string" &&
    typeof value["label"] === "string" &&
    typeof value["chance"] === "number" &&
    typeof value["x_position"] === "number" &&
    typeof value["y_position"] === "number"
  );
}

/** Return whether a value is where League draws its minimap as the engine sends it. */
export function isMinimapLayout(value: unknown): value is MinimapLayout {
  return isRecord(value) && typeof value["scale"] === "number" && typeof value["is_flipped"] === "boolean";
}

/** Return whether a value is one reason of the win chance as the engine sends it. */
export function isWinReason(value: unknown): value is WinReason {
  return isRecord(value) && typeof value["label"] === "string" && typeof value["effect"] === "number";
}

/** Return whether a value is the win chance as the engine sends it. */
export function isWinChance(value: unknown): value is WinChance {
  return isRecord(value) && typeof value["ally_chance"] === "number" && isArrayOf(value["reasons"], isWinReason);
}

/** Return whether a value is an even fight's estimate as the engine sends it. */
export function isFightEstimate(value: unknown): value is FightEstimate {
  return (
    isRecord(value) &&
    typeof value["ally_chance"] === "number" &&
    typeof value["ally_fighters"] === "number" &&
    typeof value["enemy_fighters"] === "number" &&
    typeof value["ally_physical_share"] === "number" &&
    typeof value["enemy_physical_share"] === "number"
  );
}

const CONTESTED_OBJECTIVES: ReadonlySet<string> = new Set(["dragon", "elder_dragon", "baron"]);

/** Return whether a value is a monster's contest as the engine sends it. */
export function isObjectiveContest(value: unknown): value is ObjectiveContest {
  return (
    isRecord(value) &&
    isOneOf(value["objective"], CONTESTED_OBJECTIVES) &&
    typeof value["kill_seconds"] === "number" &&
    typeof value["ally_fighters"] === "number" &&
    typeof value["contest_chance"] === "number" &&
    (value["likeliest_contester"] === null || typeof value["likeliest_contester"] === "string") &&
    typeof value["likeliest_chance"] === "number"
  );
}

const DEFENSIVE_STATS: ReadonlySet<string> = new Set(["armor", "magic_resist", "health"]);

/** Return whether a value is one defensive stat's value as the engine sends it. */
export function isDefenseValue(value: unknown): value is DefenseValue {
  return (
    isRecord(value) &&
    isOneOf(value["stat"], DEFENSIVE_STATS) &&
    typeof value["effective_health_per_hundred_gold"] === "number"
  );
}

/** Return whether a value is the You panel as the engine sends it. */
export function isYouPanel(value: unknown): value is YouPanel {
  return (
    isRecord(value) &&
    isArrayOf(value["defenses"], isDefenseValue) &&
    isNumberOrNull(value["enemy_physical_share"]) &&
    typeof value["unspent_gold"] === "number" &&
    isNumberOrNull(value["holding_gold_seconds"]) &&
    isNumberOrNull(value["creep_score_per_minute"]) &&
    isNumberOrNull(value["usual_creep_score_per_minute"]) &&
    (value["lane_opponent"] === null || isLaneOpponent(value["lane_opponent"]))
  );
}

function isLaneOpponent(value: unknown): value is LaneOpponent {
  return (
    isRecord(value) &&
    typeof value["champion_name"] === "string" &&
    typeof value["ten_minute_creep_score"] === "number" &&
    typeof value["ten_minute_gold"] === "number" &&
    typeof value["ten_minute_games"] === "number"
  );
}

/** Return whether a value is the player's preferences as the engine sends them. */
export function isOverlayPreferences(value: unknown): value is OverlayPreferences {
  return isRecord(value) && PREFERENCE_NAMES.every((name) => typeof value[name] === "boolean");
}

function isWidgetOffset(value: unknown): value is WidgetOffset {
  return (
    isRecord(value) &&
    typeof value["x_share"] === "number" &&
    typeof value["y_share"] === "number" &&
    Math.abs(value["x_share"]) <= 1 &&
    Math.abs(value["y_share"]) <= 1
  );
}

function isWidgetScale(value: unknown): value is number {
  return typeof value === "number" && value >= MIN_WIDGET_SCALE && value <= MAX_WIDGET_SCALE;
}

function isMinimapFit(value: unknown): value is MinimapFit {
  return (
    isRecord(value) &&
    typeof value["scale"] === "number" &&
    typeof value["x_share"] === "number" &&
    typeof value["y_share"] === "number" &&
    value["scale"] >= MIN_MINIMAP_FIT_SCALE &&
    value["scale"] <= MAX_MINIMAP_FIT_SCALE &&
    Math.abs(value["x_share"]) <= MAX_MINIMAP_NUDGE_SHARE &&
    Math.abs(value["y_share"]) <= MAX_MINIMAP_NUDGE_SHARE
  );
}

/** Return whether a value is a layout as the engine sends it. */
export function isOverlayLayout(value: unknown): value is OverlayLayout {
  if (
    !isRecord(value) ||
    !isRecord(value["offsets"]) ||
    !isRecord(value["scales"]) ||
    !isMinimapFit(value["minimap_fit"]) ||
    !Array.isArray(value["hidden"]) ||
    !value["hidden"].every((widget) => (MOVABLE_WIDGETS as readonly unknown[]).includes(widget)) ||
    typeof value["opacity"] !== "number" ||
    value["opacity"] < MIN_OVERLAY_OPACITY ||
    value["opacity"] > 1
  ) {
    return false;
  }
  const movable: ReadonlySet<string> = new Set(MOVABLE_WIDGETS);
  return (
    Object.entries(value["offsets"]).every(([widget, offset]) => movable.has(widget) && isWidgetOffset(offset)) &&
    Object.entries(value["scales"]).every(([widget, scale]) => movable.has(widget) && isWidgetScale(scale))
  );
}

/** Return a check of one of a state's fields that holds a list: every item passes `isItem`. */
function listOf<Item>(isItem: (item: unknown) => item is Item): (value: unknown) => string | null {
  return (value: unknown): string | null => {
    if (!Array.isArray(value)) {
      return "not a list";
    }
    const firstUnreadIndex = value.findIndex((item: unknown) => !isItem(item));
    return firstUnreadIndex === -1 ? null : `item ${String(firstUnreadIndex)}`;
  };
}

/** Return a check of one of a state's fields that holds one thing, which passes `isValue`. */
function oneOf(isValue: (value: unknown) => boolean): (value: unknown) => string | null {
  return (value: unknown): string | null => (isValue(value) ? null : "not as expected");
}

/** Return a check of one of a state's fields that holds one thing or null. */
function oneOrNull(isValue: (value: unknown) => boolean): (value: unknown) => string | null {
  return oneOf((value: unknown) => value === null || isValue(value));
}

// Each field of a state, and what is wrong with a value there, or null when the page can read it.
const STATE_FIELD_CHECKS: readonly (readonly [string, (value: unknown) => string | null])[] = [
  ["is_game_running", oneOf((value) => typeof value === "boolean")],
  ["is_summoners_rift", oneOf((value) => typeof value === "boolean")],
  ["game_time_seconds", oneOf(isNumberOrNull)],
  ["dragon", oneOrNull(isDragonTimer)],
  ["objectives", listOf(isObjectiveTimer)],
  ["buffs", listOf(isBuffTimer)],
  ["inhibitors", listOf(isInhibitorTimer)],
  ["structures", listOf(isLaneStructures)],
  ["howling_abyss_bases", listOf(isHowlingAbyssBase)],
  ["players", listOf(isPlayerCard)],
  ["numbers_window", oneOrNull(isNumbersWindow)],
  ["team_item_gold", oneOrNull(isTeamItemGold)],
  ["team_gold", oneOrNull(isTeamGold)],
  ["cooldowns", listOf(isCooldownTimer)],
  ["jungle_paths", listOf(isJunglePath)],
  ["camp_timers", listOf(isCampTimer)],
  ["control_wards", listOf(isWardEstimate)],
  ["minimap", oneOrNull(isMinimapLayout)],
  ["win_chance", oneOrNull(isWinChance)],
  ["fight", oneOrNull(isFightEstimate)],
  ["contests", listOf(isObjectiveContest)],
  ["you", oneOrNull(isYouPanel)],
  ["preferences", oneOf(isOverlayPreferences)],
  ["layout", oneOf(isOverlayLayout)],
  ["callouts", listOf(isCallout)],
];

/**
 * Return why a value is not an overlay state as this page reads one, naming the first field it
 * cannot read ("callouts: item 3"), or null when it is one. A state the page cannot read comes
 * from an engine of another build than the page's script.
 */
export function overlayStateProblem(value: unknown): string | null {
  if (!isRecord(value)) {
    return "not an object";
  }
  for (const [fieldName, problemOf] of STATE_FIELD_CHECKS) {
    const problem = problemOf(value[fieldName]);
    if (problem !== null) {
      return `${fieldName}: ${problem}`;
    }
  }
  return null;
}

/** Return whether a value is an overlay state as the engine sends it. */
export function isOverlayState(value: unknown): value is OverlayState {
  return overlayStateProblem(value) === null;
}
