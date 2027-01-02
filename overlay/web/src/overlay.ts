/**
 * The overlay's widgets: listen to the engine's stream of states and draw them.
 *
 * The engine sends a state about twice a second. Between two, the countdown is moved on from the
 * time the last one arrived, so it ticks smoothly. It is moved on only while the game's clock is
 * seen to run, the last state's clock ahead of the one before, and by no more than those two were
 * apart: the engine sends no state while the clock stands still, and a countdown that ran ahead
 * then would step back with the next state.
 *
 * With no new state the engine sends a sign of life every two seconds. Five seconds without a
 * word from it, during a game, and the page dims its widgets: their timers stand still then, and
 * must not pass for running ones.
 */

import {
  type BackEstimate,
  type BuffTimer,
  type CampTimer,
  type Callout,
  type CalloutKind,
  type CombatStats,
  type CooldownTimer,
  type DragonTimer,
  type FightEstimate,
  type GoldEstimate,
  type HowlingAbyssBase,
  type InhibitorTimer,
  type LaneStructures,
  type JunglePath,
  type LevelEstimate,
  type NextItemEstimate,
  type NumbersWindow,
  type ObjectiveContest,
  type ObjectiveTimer,
  type OverlayState,
  type PlayerCard,
  type PlayerIntel,
  type PositionClue,
  type PositionEstimate,
  type RankedStanding,
  type WardEstimate,
  type WinChance,
  type YouPanel,
  isOverlayState,
  overlayStateProblem,
} from "./state.js";
import { formatCountdown } from "./clock_text.js";
import { type LeadCall, type LeadMoment, NO_LEAD, followLead, leadCall, leadCallElement } from "./big_lead.js";
import {
  applyLayout,
  enemyStripRoomPixels,
  isEditingLayout,
  keepCalloutsBesideOverview,
  keepWidgetsInWindow,
  startLayoutEditing,
} from "./layout.js";
import { listenForMarks, markButtonsElement, reportClickRegions } from "./marking.js";
import {
  type OverviewTeam,
  aliveCount,
  formatTheirDamage,
  leadCount,
  modeRecordElements,
  nexusTurretsElement,
  numberedRowElement,
  overviewName,
  returnCount,
} from "./off_rift.js";
import { updateRoastCard } from "./roast_card.js";
import { speak } from "./speech.js";
import {
  badgePlace,
  forgetMissedPictures,
  loadTheSpellPictures,
  spellPictureElement,
} from "./spell_pictures.js";

const EVENTS_PATH = "/events";
// The stream's event that says the engine is there while it has no new state to send.
const SIGN_OF_LIFE_EVENT = "alive";
// With no word from the engine for this long during a game, the widgets dim.
const ENGINE_AWAY_AFTER_MILLISECONDS = 5000;
const RENDER_INTERVAL_MILLISECONDS = 250;
const LONGEST_EXTRAPOLATION_SECONDS = 2;
const MILLISECONDS_PER_SECOND = 1000;
const SOUL_COLORS: Readonly<Record<string, string>> = {
  Infernal: "#ff6b3d",
  Ocean: "#3fb6e8",
  Mountain: "#c49a5a",
  Cloud: "#b9d3e6",
  Hextech: "#4fd6c8",
  Chemtech: "#9bd13f",
};
const NEUTRAL_DRAGON_COLOR = "#d8b65a";
// An epic monster shows once it is this close to spawning, or up.
const UPCOMING_OBJECTIVE_SECONDS = 90;
const OBJECTIVE_NAMES: Readonly<Record<ObjectiveTimer["objective"], string>> = {
  baron: "Baron",
  rift_herald: "Herald",
  voidgrubs: "Voidgrubs",
};
const CONTESTED_NAMES: Readonly<Record<ObjectiveContest["objective"], string>> = {
  dragon: "Dragon",
  elder_dragon: "Elder",
  baron: "Baron",
};
// The likeliest enemy to contest is named from this chance.
const NAMED_CONTESTER_CHANCE = 0.2;
const BUFF_NAMES: Readonly<Record<BuffTimer["buff"], string>> = {
  baron: "Baron buff",
  elder: "Elder buff",
};
const LANE_NAMES: Readonly<Record<InhibitorTimer["lane"], string>> = {
  top: "top",
  mid: "mid",
  bot: "bot",
};
const ONE_THOUSAND = 1000;
// A next item less likely than this is shown as a guess, with "?".
const LIKELY_NEXT_ITEM = 0.5;
// From this chance an enemy is taken to be able to afford their next item.
const LIKELY_TO_AFFORD = 0.75;
// The enemy strip shows each enemy's rank and record until then, when it matters for the laning
// phase; later it is the same line in every row, and only "Detailed enemy rows" keeps it.
const INTEL_SHOWN_UNTIL_SECONDS = 180;
const UNRANKED_TEXT = "Unranked";
// The fight chance shows only with at least this many alive on each side: "0v1" says nothing.
const FEWEST_FIGHTERS_SHOWN = 2;
const PERCENT = 100;
// A win chance above this leans to the player's team.
const EVEN_CHANCE = 0.5;
// At most this many camps are shown under the strip's header.
const SHOWN_CAMP_COUNT = 4;
// At most this many of the enemies' control wards are shown under it.
const SHOWN_WARD_COUNT = 3;
// An enemy's likely place is shown once they have been unseen this long.
const LOCATION_SHOWN_AFTER_SECONDS = 10;
// An enemy's latest clue to their place is shown for this long after it.
const CLUE_SHOWN_SECONDS = 120;
// An enemy's last trip to base is shown for this long after they shopped.
const BACK_SHOWN_SECONDS = 90;
// An enemy's next power level (6, 11, 16) is shown once it is estimated this close.
const POWER_LEVEL_SHOWN_SECONDS = 90;
// A band narrower than this rounds to nothing at one decimal of a thousand, so it is left out.
const SMALLEST_BAND_SHOWN_GOLD = 50;
const ROLE_ORDER: readonly string[] = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"];
const ROLE_SHORT_NAMES: Readonly<Record<string, string>> = {
  TOP: "TOP",
  JUNGLE: "JGL",
  MIDDLE: "MID",
  BOTTOM: "BOT",
  UTILITY: "SUP",
};
// A timer whose rule is not yet confirmed for this season is shown with this mark.
const PROVISIONAL_MARK = "~";

/** One small pill of the objective strip: its words, its time, and how it is styled. */
interface Pill {
  readonly label: string;
  // A count of who is alive, drawn large between the label and the time; only "alive" and
  // "return" have one.
  readonly countText?: string;
  readonly timeText: string;
  // What a big lead is worth now, after the time; only "alive" has one.
  readonly leadCall?: LeadCall;
  // How many of that side's two nexus turrets stand, drawn after the time; only "inhibitor" has it.
  readonly nexusTurretsStanding?: number;
  readonly kind: "numbers" | "alive" | "return" | "objective" | "buff" | "inhibitor" | "structures" | "contest";
  readonly side: "ally" | "enemy" | "neutral";
  readonly isUp: boolean;
}

// When the strip is wider than the window, pills are left out until it fits, the highest rank
// here first and, within a rank, the last in the strip first. What asks for an action now (a
// numbers window, a monster up or close, its contest) goes last; what a player can read off the
// map (turrets down, an inhibitor's timer) goes first.
const PILL_DROP_RANKS: Readonly<Record<Pill["kind"], number>> = {
  numbers: 0,
  alive: 0,
  return: 0,
  objective: 1,
  contest: 2,
  buff: 3,
  inhibitor: 4,
  structures: 5,
};
// The strip keeps this far from each edge of the window, in pixels.
const STRIP_EDGE_GAP_PIXELS = 8;

/**
 * A state from the engine, when it arrived on this page's clock, and how far the game's clock may
 * be moved on from it until the next one comes.
 */
interface ReceivedState {
  readonly state: OverlayState;
  readonly receivedAtMilliseconds: number;
  readonly longestExtrapolationSeconds: number;
}

let latestReceivedState: ReceivedState | null = null;
// Whether the count of a lead shows, off the Rift: once it does, it stays until the lead is gone.
let isLeadCountShown = false;
// What is said of a big lead beside it, which goes by what was said a moment ago.
let followedLead = NO_LEAD;
// When the engine was last heard, a state or a sign of life, on this page's clock.
let engineHeardAtMilliseconds: number | null = null;
// Whether Tab or Option is held, as the macOS app tells the page; the details show while it is.
let isDetailsKeyHeld = false;
// The callouts already read aloud, so that one held back at a glance is not spoken when it shows.
const spokenCalloutIds = new Set<string>();
// At a glance, the newest callouts only; holding the key shows every one.
const GLANCE_CALLOUT_COUNT = 2;
// The callouts worth a look away from a fight: each asks for an action now. The rest (a level
// close, a trip to base, a one-trick) wait for the key or the death screen, and are not spoken (the
// owner: "if it is goign to take my eyes off fights, it needs to be wort while info").
const GLANCE_CALLOUT_KINDS: ReadonlySet<CalloutKind> = new Set<CalloutKind>([
  "numbers_window",
  "objective_soon",
  "cooldown_ready",
  "missing",
  "jungle_start",
  "jungle_four_minutes",
  "inhibitor_open",
  "suggestion",
]);
// Never on screen (the owner, 2026-10-29: "I don't want the extra clutter"). A friend's moment
// (11.6) and a team call (11.9) are lines for chat, copied with ⌃⌥C when asked for. A level 6 and
// an item likely bought were pop-ups for what the enemy strip already shows, its R and its gold;
// the item is a guess from components, recent games and class, not a build seen.
const OFF_SCREEN_CALLOUT_KINDS: ReadonlySet<CalloutKind> = new Set<CalloutKind>([
  "moment",
  "team_call",
  "level_spike",
  "item_soon",
]);

declare global {
  interface Window {
    /** Called by the macOS app when Tab or Option is pressed or let go. */
    leagueasymodeSetDetailsHeld?: (isHeld: boolean) => void;
  }
}

/**
 * Return whether the details show now: the win and fight chances, gold, the You panel, each
 * enemy's second line, the spell buttons and every callout. With "Details only while Tab or ⌥ is
 * held", the default, only while that key is held, or while the widgets are moved; at a glance the
 * overlay is the timers, the newest callouts and one short line an enemy (the owner: "thers still
 * too much visual clutter … maybe extra details onyl show if i hit tab"). Being dead no longer
 * shows them: the death screen is where ARAM's augments and the shop are ("i should only show
 * when i tab").
 */
function areDetailsShown(state: OverlayState): boolean {
  return !state.preferences.details_on_hold || isDetailsKeyHeld || isEditingLayout();
}

/**
 * Return how far the game's clock may be moved on from a new state: as long as it and the state
 * before were apart, a couple of seconds at most, when the clock ran between the two; not at all
 * when it stood still, or when there is no state before to tell.
 */
function longestExtrapolationSeconds(
  previous: ReceivedState | null,
  gameTimeSeconds: number | null,
  receivedAtMilliseconds: number,
): number {
  const previousGameTimeSeconds = previous?.state.game_time_seconds ?? null;
  if (
    previous === null ||
    previousGameTimeSeconds === null ||
    gameTimeSeconds === null ||
    gameTimeSeconds <= previousGameTimeSeconds
  ) {
    return 0;
  }
  const secondsApart = (receivedAtMilliseconds - previous.receivedAtMilliseconds) / MILLISECONDS_PER_SECOND;
  return Math.min(Math.max(secondsApart, 0), LONGEST_EXTRAPOLATION_SECONDS);
}

/** Return the game's clock now, moved on from the last state while the clock is seen to run. */
function currentGameTimeSeconds(received: ReceivedState, nowMilliseconds: number): number | null {
  const reportedGameTimeSeconds = received.state.game_time_seconds;
  if (reportedGameTimeSeconds === null) {
    return null;
  }
  const elapsedSeconds = (nowMilliseconds - received.receivedAtMilliseconds) / MILLISECONDS_PER_SECOND;
  return reportedGameTimeSeconds + Math.min(Math.max(elapsedSeconds, 0), received.longestExtrapolationSeconds);
}

/** Return the small line under the timer: the dragons each side has, and the soul. */
function dragonDetail(dragon: DragonTimer): string {
  const countText = `${dragon.ally_dragon_count}–${dragon.enemy_dragon_count}`;
  if (dragon.soul_holder !== null) {
    const holderText = dragon.soul_holder === "ally" ? "Your" : "Enemy";
    const soulText = dragon.soul_type === null ? "soul" : `${dragon.soul_type} soul`;
    return `${countText} · ${holderText} ${soulText}`;
  }
  if (dragon.soul_type !== null) {
    return `${countText} · ${dragon.soul_type} rift`;
  }
  return countText;
}

/** Return an element of the page by its id, failing loudly if the page lacks it. */
function requireElement(elementId: string): HTMLElement {
  const element = document.getElementById(elementId);
  if (element === null) {
    throw new Error(`the overlay page has no #${elementId}`);
  }
  return element;
}

/** Draw the dragon widget for the latest state, or hide it when no game runs. */
function renderDragonWidget(nowMilliseconds: number): void {
  const widget = requireElement("dragon-widget");
  const received = latestReceivedState;
  const dragon = received?.state.dragon ?? null;
  const gameTimeSeconds = received === null ? null : currentGameTimeSeconds(received, nowMilliseconds);
  if (received === null || !received.state.is_game_running || dragon === null || gameTimeSeconds === null) {
    widget.hidden = true;
    return;
  }
  const remainingSeconds = dragon.spawns_at_game_time_seconds - gameTimeSeconds;
  const isUp = remainingSeconds <= 0;
  widget.hidden = false;
  widget.dataset["state"] = isUp ? "alive" : "waiting";
  requireElement("dragon-label").textContent = dragon.objective === "elder_dragon" ? "Elder" : "Dragon";
  requireElement("dragon-time").textContent = isUp ? "up" : formatCountdown(remainingSeconds);
  requireElement("dragon-detail").textContent = dragonDetail(dragon);
  requireElement("dragon-icon").style.backgroundColor =
    (dragon.soul_type !== null ? SOUL_COLORS[dragon.soul_type] : undefined) ?? NEUTRAL_DRAGON_COLOR;
}

/** Return the pill for an epic monster, or null when it is gone or not yet close. */
export function objectivePill(timer: ObjectiveTimer, gameTimeSeconds: number): Pill | null {
  const spawnsAtSeconds = timer.spawns_at_game_time_seconds;
  if (timer.status === "gone" || spawnsAtSeconds === null) {
    return null;
  }
  const remainingSeconds = spawnsAtSeconds - gameTimeSeconds;
  if (remainingSeconds > UPCOMING_OBJECTIVE_SECONDS) {
    return null;
  }
  const isUp = remainingSeconds <= 0;
  const provisionalMark = timer.is_rule_verified ? "" : PROVISIONAL_MARK;
  return {
    label: OBJECTIVE_NAMES[timer.objective],
    timeText: isUp ? "up" : `${provisionalMark}${formatCountdown(remainingSeconds)}`,
    kind: "objective",
    side: "neutral",
    isUp,
  };
}

/** Return the pill for a running buff, or null once it has run out. */
export function buffPill(timer: BuffTimer, gameTimeSeconds: number): Pill | null {
  const remainingSeconds = timer.ends_at_game_time_seconds - gameTimeSeconds;
  if (remainingSeconds <= 0) {
    return null;
  }
  const holderText = timer.holder === "ally" ? "Your" : "Enemy";
  return {
    label: `${holderText} ${BUFF_NAMES[timer.buff].toLowerCase()}`,
    timeText: formatCountdown(remainingSeconds),
    kind: "buff",
    side: timer.holder,
    isUp: false,
  };
}

/**
 * Return the pill for a destroyed inhibitor, or null once it is back. Its lane is named on the
 * Rift only: ARAM's map has one inhibitor a side. There the nexus can be hit while the inhibitor is
 * down and no nexus turret stands, so the pill has those turrets, and says "Nexus open" without.
 *
 * @param bases What stands of each base on ARAM's map; empty on the Rift and while not known.
 */
export function inhibitorPill(
  timer: InhibitorTimer,
  gameTimeSeconds: number,
  isOnTheRift: boolean,
  bases: readonly HowlingAbyssBase[],
): Pill | null {
  const remainingSeconds = timer.respawns_at_game_time_seconds - gameTimeSeconds;
  if (remainingSeconds <= 0) {
    return null;
  }
  const isYours = timer.side === "ally";
  const sideText = isYours ? "Your" : "Enemy";
  const provisionalMark = timer.is_rule_verified ? "" : PROVISIONAL_MARK;
  const pill: Pill = {
    label: isOnTheRift ? `${sideText} ${LANE_NAMES[timer.lane]} inhib` : `${sideText} inhib`,
    timeText: `${provisionalMark}${formatCountdown(remainingSeconds)}`,
    kind: "inhibitor",
    side: timer.side,
    isUp: false,
  };
  const standingCount = bases.find((base) => base.side === timer.side)?.nexus_turrets_standing;
  if (standingCount === undefined) {
    return pill;
  }
  return standingCount > 0
    ? { ...pill, nexusTurretsStanding: standingCount }
    : { ...pill, label: isYours ? "Your nexus open" : "Nexus open" };
}

/**
 * Return the pill of one side's turrets down, lane by lane: "Enemy turrets · top 1 · bot 3, inhib
 * open"; null while that side has lost none.
 */
export function structuresPill(structures: readonly LaneStructures[], side: "ally" | "enemy"): Pill | null {
  const lanes = structures.filter((lane) => lane.side === side);
  if (lanes.length === 0) {
    return null;
  }
  return {
    label: side === "ally" ? "Your turrets" : "Enemy turrets",
    timeText: lanes
      .map(
        (lane) =>
          `${LANE_NAMES[lane.lane]} ${String(lane.turrets_down)}${lane.is_inhibitor_exposed ? ", inhib open" : ""}`,
      )
      .join(" · "),
    kind: "structures",
    side,
    isUp: false,
  };
}

/**
 * Return the pill for a numbers window, or null once it has closed. Its time runs to the first of
 * those enemies' return, when the count it stands beside is one less.
 */
export function numbersPill(window: NumbersWindow, gameTimeSeconds: number): Pill | null {
  const firstBackAtSeconds =
    window.enemies_back_at_game_time_seconds[0] ?? window.ends_at_game_time_seconds;
  const remainingSeconds = firstBackAtSeconds - gameTimeSeconds;
  if (remainingSeconds <= 0) {
    return null;
  }
  const enemyText = window.enemy_dead_count === 1 ? "enemy" : "enemies";
  return {
    label: `${window.enemy_dead_count} ${enemyText} down (${window.ally_dead_count} of yours)`,
    timeText: formatCountdown(remainingSeconds),
    kind: "numbers",
    side: "ally",
    isUp: false,
  };
}

/** Return the pill of a monster's contest: "Baron ~0:38 with 4", "contest ~60% (Vi)". */
export function contestPill(contest: ObjectiveContest): Pill {
  const contester = contest.likeliest_contester;
  const contesterText =
    contester !== null && contest.likeliest_chance >= NAMED_CONTESTER_CHANCE ? ` (${contester})` : "";
  return {
    label: `${CONTESTED_NAMES[contest.objective]} ~${formatCountdown(contest.kill_seconds)} with ${String(contest.ally_fighters)}`,
    timeText: `contest ~${String(Math.round(contest.contest_chance * PERCENT))}%${contesterText}`,
    kind: "contest",
    side: contest.contest_chance >= EVEN_CHANCE ? "enemy" : "ally",
    isUp: false,
  };
}

/**
 * Return the pill that counts who is alive, off the Rift: what you come back to while you are
 * dead, or else your team's lead, with what there is to say of a big one; null with neither.
 */
function aliveCountPill(moment: LeadMoment): Pill | null {
  const { players, gameTimeSeconds } = moment;
  const lead = leadCount(players, gameTimeSeconds, isLeadCountShown);
  isLeadCountShown = lead !== null;
  followedLead = followLead(followedLead, moment);
  const call = leadCall(followedLead, moment);
  // "Time's up" is there until just after the lead is gone, and keeps the count with it.
  const countWithCall = call?.kind === "times_up" ? aliveCount(players, gameTimeSeconds) : null;
  const count = returnCount(players, gameTimeSeconds) ?? lead ?? countWithCall;
  if (count === null) {
    return null;
  }
  const pill: Pill = {
    label: count.beforeText,
    countText: count.countText,
    timeText: count.afterText,
    kind: count.kind,
    side: "neutral",
    isUp: false,
  };
  return call === null || count.kind !== "alive" ? pill : { ...pill, leadCall: call };
}

/** Return the pill of a numbers advantage on the Rift, or of who is alive off it. */
function standingPill(state: OverlayState, gameTimeSeconds: number): Pill | null {
  if (!state.is_summoners_rift) {
    return aliveCountPill({
      players: state.players,
      bases: state.howling_abyss_bases,
      inhibitors: state.inhibitors,
      gameTimeSeconds,
    });
  }
  return state.numbers_window === null ? null : numbersPill(state.numbers_window, gameTimeSeconds);
}

/** Return every pill to show beside the dragon, in a steady order. */
function stripPills(state: OverlayState, gameTimeSeconds: number): Pill[] {
  const candidatePills = [
    standingPill(state, gameTimeSeconds),
    ...state.objectives.map((timer) => objectivePill(timer, gameTimeSeconds)),
    ...state.buffs.map((timer) => buffPill(timer, gameTimeSeconds)),
    ...state.inhibitors.map((timer) =>
      inhibitorPill(timer, gameTimeSeconds, state.is_summoners_rift, state.howling_abyss_bases),
    ),
    structuresPill(state.structures, "enemy"),
    structuresPill(state.structures, "ally"),
    ...(state.preferences.show_contests ? state.contests.map(contestPill) : []),
  ];
  return candidatePills.filter((pill): pill is Pill => pill !== null);
}

/** Return the element that draws one pill. */
function pillElement(pill: Pill): HTMLElement {
  const element = document.createElement("span");
  element.className = "pill";
  element.dataset["kind"] = pill.kind;
  element.dataset["side"] = pill.side;
  element.dataset["state"] = pill.isUp ? "alive" : "waiting";
  const labelElement = document.createElement("span");
  labelElement.className = "pill-label";
  labelElement.textContent = pill.label;
  element.append(labelElement);
  if (pill.countText !== undefined) {
    const countElement = document.createElement("span");
    countElement.className = "pill-count";
    countElement.textContent = pill.countText;
    element.append(countElement);
  }
  if (pill.timeText !== "") {
    const timeElement = document.createElement("span");
    timeElement.className = "pill-time";
    timeElement.textContent = pill.timeText;
    element.append(timeElement);
  }
  if (pill.leadCall !== undefined) {
    element.append(leadCallElement(pill.leadCall));
  }
  if (pill.nexusTurretsStanding !== undefined) {
    element.append(nexusTurretsElement(pill.nexusTurretsStanding));
  }
  return element;
}

/** Draw the pills beside the dragon: other monsters, buffs and inhibitors. */
function renderObjectivePills(nowMilliseconds: number): void {
  const pillRow = requireElement("objective-pills");
  const received = latestReceivedState;
  const gameTimeSeconds = received === null ? null : currentGameTimeSeconds(received, nowMilliseconds);
  if (received === null || !received.state.is_game_running || gameTimeSeconds === null) {
    pillRow.replaceChildren();
    // The page outlives the game: a lead it ended in is none of the next one's.
    followedLead = NO_LEAD;
    isLeadCountShown = false;
    return;
  }
  const pills = stripPills(received.state, gameTimeSeconds);
  const pillElements = pills.map(pillElement);
  pillRow.replaceChildren(...pillElements);
  dropPillsUntilTheStripFits(pills, pillElements);
}

/** Return how wide the objective strip is drawn: the dragon widget and the pills beside it. */
function stripWidthPixels(): number {
  const boxes = [requireElement("dragon-widget"), requireElement("objective-pills")]
    .map((element) => element.getBoundingClientRect())
    .filter((box) => box.width > 0);
  if (boxes.length === 0) {
    return 0;
  }
  return Math.max(...boxes.map((box) => box.right)) - Math.min(...boxes.map((box) => box.left));
}

/**
 * Leave pills out of the strip, the least urgent first, until it is no wider than the window. A
 * busy late game holds more than a 1280-point window has room for, and a strip that runs past
 * both edges loses its first and last pills, whichever they are.
 */
function dropPillsUntilTheStripFits(pills: readonly Pill[], pillElements: readonly HTMLElement[]): void {
  const widestPixels = window.innerWidth - 2 * STRIP_EDGE_GAP_PIXELS;
  const dropOrder = pills
    .map((pill, pillIndex) => ({ dropRank: PILL_DROP_RANKS[pill.kind], pillIndex }))
    .sort((first, second) => second.dropRank - first.dropRank || second.pillIndex - first.pillIndex);
  for (const { pillIndex } of dropOrder) {
    if (stripWidthPixels() <= widestPixels) {
      return;
    }
    pillElements[pillIndex]?.remove();
  }
}

/** Return gold in thousands with one decimal: 3400 is "3.4k". */
export function formatGold(gold: number): string {
  return formatThousands(gold);
}

/** Return a number in thousands with one decimal: "3.4k". */
export function formatThousands(amount: number): string {
  return `${(amount / ONE_THOUSAND).toFixed(1)}k`;
}

/**
 * Return a lead as it is shown, to the nearest 100 gold. A lead is colored by this too, so that
 * one that reads "even" is not in a team's color.
 */
export function shownGoldLead(leadGold: number): number {
  return Math.round(leadGold / 100) * 100;
}

/** Return a team's item-gold lead with its sign: "+1.2k", "−0.8k", or "even". */
export function formatGoldLead(leadGold: number): string {
  const roundedLead = shownGoldLead(leadGold);
  if (roundedLead === 0) {
    return "even";
  }
  return roundedLead > 0 ? `+${formatGold(roundedLead)}` : `\u2212${formatGold(-roundedLead)}`;
}

/** Return a band of gold to add after an amount: " ±0.3k", or nothing when it is too narrow. */
export function formatBand(bandGold: number): string {
  return bandGold >= SMALLEST_BAND_SHOWN_GOLD ? ` \u00b1${formatThousands(bandGold)}` : "";
}

/** Return what an enemy holds unspent, with its band: "1.4k ±0.3k unspent". */
export function formatUnspentGold(gold: GoldEstimate): string {
  return `${formatThousands(gold.unspent_gold)}${formatBand(gold.unspent_band_gold)} unspent`;
}

/**
 * Return when an enemy reaches their next power level, "6 in ~0:35", or null when that is not
 * known or more than 90 seconds away.
 */
export function formatPowerLevelSoon(estimate: LevelEstimate, gameTimeSeconds: number): string | null {
  const reachesAtSeconds = estimate.power_level_at_game_time_seconds;
  if (estimate.next_power_level === null || reachesAtSeconds === null) {
    return null;
  }
  const remainingSeconds = reachesAtSeconds - gameTimeSeconds;
  if (remainingSeconds > POWER_LEVEL_SHOWN_SECONDS) {
    return null;
  }
  return remainingSeconds <= 0
    ? `${String(estimate.next_power_level)} any moment`
    : `${String(estimate.next_power_level)} in ~${formatCountdown(remainingSeconds)}`;
}

/**
 * Return an enemy's last trip to base, "went back 7:42 · returns ~0:24", or null once it is 90
 * seconds old.
 */
export function formatLastBack(back: BackEstimate, gameTimeSeconds: number): string | null {
  if (gameTimeSeconds - back.shopped_at_game_time_seconds > BACK_SHOWN_SECONDS) {
    return null;
  }
  const shoppedText = `went back ${formatCountdown(back.shopped_at_game_time_seconds)}`;
  const returnsInSeconds = back.returns_at_game_time_seconds - gameTimeSeconds;
  return returnsInSeconds > 0
    ? `${shoppedText} \u00b7 returns ~${formatCountdown(returnsInSeconds)}`
    : shoppedText;
}

/** Return an enemy's likely next item: "next Infinity Edge · 2.1k left · 40% now". */
export function formatNextItem(estimate: NextItemEstimate): string {
  const guessMark = estimate.likelihood < LIKELY_NEXT_ITEM ? "?" : "";
  const parts = [
    `next ${estimate.item_name}${guessMark}`,
    `${formatThousands(estimate.remaining_gold)} left`,
  ];
  if (estimate.chance_to_afford !== null) {
    parts.push(`${String(Math.round(estimate.chance_to_afford * PERCENT))}% now`);
  }
  return parts.join(" \u00b7 ");
}

/** Return an enemy's latest clue to their place, "at Dragon 0:40 ago", or null once it is old. */
export function formatLastClue(clue: PositionClue, gameTimeSeconds: number): string | null {
  const ageSeconds = gameTimeSeconds - clue.game_time_seconds;
  if (ageSeconds > CLUE_SHOWN_SECONDS) {
    return null;
  }
  return `${clue.place} ${formatCountdown(ageSeconds)} ago`;
}

/** Return where an unseen enemy likely is, "likely bot lane 60% · unseen 0:25", or null. */
export function formatLocation(location: PositionEstimate): string | null {
  const likeliest = location.regions[0];
  const unseenSeconds = location.unseen_seconds;
  if (likeliest === undefined || unseenSeconds === null || unseenSeconds < LOCATION_SHOWN_AFTER_SECONDS) {
    return null;
  }
  const chanceText = `${String(Math.round(likeliest.chance * PERCENT))}%`;
  return `likely ${likeliest.label} ${chanceText} \u00b7 unseen ${formatCountdown(unseenSeconds)}`;
}

/** Return a jungler's likely path, "path their red → their krugs · next their raptors ~0:15". */
export function formatJunglePath(path: JunglePath, gameTimeSeconds: number): string | null {
  if (path.recent_camps.length === 0) {
    return null;
  }
  const parts = [`path ${path.recent_camps.join(" \u2192 ")}`];
  const nextAtSeconds = path.next_camp_at_game_time_seconds;
  if (path.next_camp !== null && nextAtSeconds !== null) {
    parts.push(`next ${path.next_camp} ~${formatCountdown(nextAtSeconds - gameTimeSeconds)}`);
  }
  return parts.join(" \u00b7 ");
}

/** Return the camps down and when each is back: "Camps: their krugs 1:10 · their red 3:40". */
export function formatCampTimers(timers: readonly CampTimer[], gameTimeSeconds: number): string | null {
  const upcoming = timers.filter((timer) => timer.respawns_at_game_time_seconds > gameTimeSeconds);
  if (upcoming.length === 0) {
    return null;
  }
  const shown = upcoming
    .slice(0, SHOWN_CAMP_COUNT)
    .map((timer) => `${timer.label} ${formatCountdown(timer.respawns_at_game_time_seconds - gameTimeSeconds)}`);
  return `Camps: ${shown.join(" \u00b7 ")}`;
}

/** Return the enemies' control wards likely down: "Wards: Vi likely top river 60% · 2:10 ago". */
export function formatEnemyWards(wards: readonly WardEstimate[], gameTimeSeconds: number): string | null {
  const enemyWards = wards.filter((ward) => ward.side === "enemy").slice(0, SHOWN_WARD_COUNT);
  if (enemyWards.length === 0) {
    return null;
  }
  const shown = enemyWards.map(
    (ward) =>
      `${ward.champion_name} likely ${ward.label} ${String(Math.round(ward.chance * PERCENT))}% \u00b7 ` +
      `${formatCountdown(gameTimeSeconds - ward.placed_at_game_time_seconds)} ago`,
  );
  return `Wards: ${shown.join("; ")}`;
}

/** Return a header of the enemy strip: a label and the player's team's lead, colored by side. */
function leadElement(className: string, label: string, leadGold: number, valueText: string): HTMLElement {
  const header = document.createElement("div");
  header.className = `item-lead ${className}`;
  header.dataset["lead"] = leadGold > 0 ? "ally" : leadGold < 0 ? "enemy" : "even";
  const labelElement = document.createElement("span");
  labelElement.textContent = label;
  const valueElement = document.createElement("span");
  valueElement.className = "item-lead-value";
  valueElement.textContent = valueText;
  header.append(labelElement, valueElement);
  return header;
}

/** Return the win chance in words, with its two reasons: "~64% · gold +2.1k, Baron". */
export function formatWinChance(chance: WinChance): string {
  const percentText = `~${String(Math.round(chance.ally_chance * PERCENT))}%`;
  const reasonsText = chance.reasons.map((reason) => reason.label).join(", ");
  return reasonsText === "" ? percentText : `${percentText} \u00b7 ${reasonsText}`;
}

/**
 * Return an even fight's chance in words: "~71% 5v4 · their damage 70% physical". Off the Rift
 * without their damage, which the You panel says there.
 */
export function formatFight(fight: FightEstimate, isOnTheRift: boolean): string {
  const percentText = `~${String(Math.round(fight.ally_chance * PERCENT))}%`;
  const countsText =
    fight.ally_fighters === fight.enemy_fighters
      ? ""
      : ` ${String(fight.ally_fighters)}v${String(fight.enemy_fighters)}`;
  if (!isOnTheRift) {
    return `${percentText}${countsText}`;
  }
  const physicalText = `their damage ${String(Math.round(fight.enemy_physical_share * PERCENT))}% physical`;
  return `${percentText}${countsText} \u00b7 ${physicalText}`;
}

/**
 * Return the enemy strip's headers: the win chance, an even fight's chance, the item-gold lead and
 * the estimated gold lead, when known. The item-gold lead is the Rift's only: Mayhem's augments
 * hand out items of their own, and in the recorded games it named the right leader in 371 minutes
 * of 714.
 */
function leadElements(state: OverlayState): HTMLElement[] {
  const headers: HTMLElement[] = [];
  const winChance = state.preferences.show_win_chance ? state.win_chance : null;
  if (winChance !== null) {
    // Colored by side like a lead: "ally" above an even chance.
    const leaning = Math.round((winChance.ally_chance - EVEN_CHANCE) * PERCENT);
    headers.push(leadElement("win-chance", "Win", leaning, formatWinChance(winChance)));
  }
  const shownFight = state.preferences.show_fight_chance ? state.fight : null;
  const fight =
    shownFight !== null &&
    shownFight.ally_fighters >= FEWEST_FIGHTERS_SHOWN &&
    shownFight.enemy_fighters >= FEWEST_FIGHTERS_SHOWN
      ? shownFight
      : null;
  if (fight !== null) {
    const fightLeaning = Math.round((fight.ally_chance - EVEN_CHANCE) * PERCENT);
    headers.push(leadElement("fight-chance", "Fight now", fightLeaning, formatFight(fight, state.is_summoners_rift)));
  }
  const itemGold = state.is_summoners_rift ? state.team_item_gold : null;
  if (itemGold !== null) {
    const itemLeadGold = itemGold.ally_item_gold - itemGold.enemy_item_gold;
    headers.push(
      leadElement("items", "Item gold", shownGoldLead(itemLeadGold), formatGoldLead(itemLeadGold)),
    );
  }
  const teamGold = state.team_gold;
  if (teamGold !== null) {
    const goldLead = teamGold.ally_total_gold - teamGold.enemy_total_gold;
    const valueText = `${formatGoldLead(goldLead)}${formatBand(teamGold.lead_band_gold)}`;
    headers.push(leadElement("gold-lead", "Gold", shownGoldLead(goldLead), valueText));
  }
  return headers;
}

/** Return the line of an enemy's defensive stats: "1.3k HP · 59 AR · 39 MR". */
export function formatDefensiveStats(stats: CombatStats): string {
  const healthText = `${formatThousands(stats.health)} HP`;
  return [healthText, `${Math.round(stats.armor)} AR`, `${Math.round(stats.magic_resist)} MR`].join(" · ");
}

const TIER_SHORT_NAMES: Readonly<Record<string, string>> = {
  IRON: "I",
  BRONZE: "B",
  SILVER: "S",
  GOLD: "G",
  PLATINUM: "P",
  EMERALD: "E",
  DIAMOND: "D",
  MASTER: "M",
  GRANDMASTER: "GM",
  CHALLENGER: "C",
};
const DIVISION_NUMBERS: Readonly<Record<string, string>> = { I: "1", II: "2", III: "3", IV: "4" };
const APEX_TIERS: ReadonlySet<string> = new Set(["MASTER", "GRANDMASTER", "CHALLENGER"]);
// A streak this long is worth naming.
const NOTABLE_STREAK = 3;
// With this many recent games and none on the champion, it is new to them.
const GAMES_TO_CALL_A_CHAMPION_NEW = 10;

/** Return a rank in short: "P4" for Platinum IV, "M 120" for Master with 120 LP. */
export function formatRank(ranked: RankedStanding | null): string {
  if (ranked === null) {
    return "Unranked";
  }
  const tierName = TIER_SHORT_NAMES[ranked.tier] ?? ranked.tier;
  if (APEX_TIERS.has(ranked.tier)) {
    return `${tierName} ${String(ranked.league_points)}`;
  }
  return `${tierName}${DIVISION_NUMBERS[ranked.division] ?? ""}`;
}

/** Return a player's record in one line: "P4 · 3–2 W3 · 3 on champ · off-role (MID)". */
export function formatIntel(intel: PlayerIntel): string {
  const parts = [formatRank(intel.ranked)];
  if (intel.recent_game_count > 0) {
    const lossCount = intel.recent_game_count - intel.recent_win_count;
    const streakText =
      Math.abs(intel.streak) >= NOTABLE_STREAK
        ? ` ${intel.streak > 0 ? "W" : "L"}${String(Math.abs(intel.streak))}`
        : "";
    parts.push(`${String(intel.recent_win_count)}\u2013${String(lossCount)}${streakText}`);
  }
  if (intel.champion_game_count > 0) {
    const championText = intel.is_one_trick ? " (one-trick)" : intel.is_main_champion ? " (main)" : "";
    parts.push(`${String(intel.champion_game_count)} on champ${championText}`);
  } else if (intel.recent_game_count >= GAMES_TO_CALL_A_CHAMPION_NEW) {
    parts.push("new on champ");
  }
  if (intel.is_off_role) {
    parts.push(`off-role (${ROLE_SHORT_NAMES[intel.usual_position] ?? intel.usual_position})`);
  }
  if (intel.jungle_start_side !== null) {
    const halfText = intel.jungle_start_half !== null ? ` (${intel.jungle_start_half})` : "";
    parts.push(
      `starts ${intel.jungle_start_side}${halfText} ${String(intel.jungle_start_count)}/${String(intel.jungle_start_games)}`,
    );
  }
  if (intel.four_minute_half !== null) {
    parts.push(
      `4:00 ${intel.four_minute_half} ${String(intel.four_minute_count)}/${String(intel.four_minute_games)}`,
    );
  }
  if (intel.ten_minute_creep_score !== null && intel.ten_minute_gold !== null) {
    parts.push(
      `10:00 ${String(Math.round(intel.ten_minute_creep_score))} CS ${formatThousands(intel.ten_minute_gold)}`,
    );
  }
  return parts.join(" \u00b7 ");
}

/** Return an enemy's ultimate's rank as their row shows it, "R2" or "no R", or null when unknown. */
export function formatUltimateRank(rank: number | null): string | null {
  if (rank === null) {
    return null;
  }
  return rank === 0 ? "no R" : `R${String(rank)}`;
}

/**
 * Return the line of an enemy's numbers in the detailed rows: their health, armor and magic resist
 * and the gold they hold, as far as each is known; null when neither is. They share a line, for
 * two would take the room of every other line in a small window.
 */
function enemyNumbersElement(card: PlayerCard): HTMLElement | null {
  const numberElements: HTMLElement[] = [];
  if (card.combat_stats !== null) {
    const statsElement = document.createElement("span");
    statsElement.className = "enemy-stats";
    statsElement.dataset["source"] = card.combat_stats.source;
    statsElement.textContent = formatDefensiveStats(card.combat_stats);
    numberElements.push(statsElement);
  }
  if (card.gold !== null) {
    const unspentElement = document.createElement("span");
    unspentElement.className = "enemy-unspent";
    unspentElement.dataset["source"] = card.gold.source;
    unspentElement.textContent = formatUnspentGold(card.gold);
    numberElements.push(unspentElement);
  }
  if (numberElements.length === 0) {
    return null;
  }
  const line = document.createElement("span");
  line.className = "enemy-numbers";
  line.append(...numberElements);
  return line;
}

/** Return an enemy's name as their row has it, a friend on the other team starred. */
function enemyNameElement(card: PlayerCard): HTMLElement {
  const nameElement = document.createElement("span");
  nameElement.className = "enemy-name";
  nameElement.textContent = card.champion_name;
  if (card.is_friend) {
    // A friend on the other team (phase 11.5): marked, never named.
    const friendElement = document.createElement("span");
    friendElement.className = "enemy-friend";
    friendElement.textContent = "★";
    friendElement.title = "On your friends list";
    friendElement.setAttribute("aria-label", "friend");
    nameElement.append(friendElement);
  }
  return nameElement;
}

/**
 * Return an enemy's marked spells that are not back yet.
 *
 * @param cooldowns Every spell marked on an enemy.
 */
function runningCooldownsOf(
  card: PlayerCard,
  cooldowns: readonly CooldownTimer[],
  gameTimeSeconds: number,
): CooldownTimer[] {
  return cooldowns.filter(
    (timer) =>
      timer.champion_name === card.champion_name && timer.ready_at_game_time_seconds > gameTimeSeconds,
  );
}

/** Return the badges of an enemy's marked spells, or null when none runs. */
function cooldownsElement(
  card: PlayerCard,
  runningCooldowns: readonly CooldownTimer[],
  gameTimeSeconds: number,
): HTMLElement | null {
  if (runningCooldowns.length === 0) {
    return null;
  }
  const element = document.createElement("span");
  element.className = "enemy-cooldowns";
  element.replaceChildren(
    ...runningCooldowns.map((timer, index) => {
      // A spell marked twice has two badges, each with a picture of its own.
      const marksBefore = runningCooldowns.slice(0, index).filter((earlier) => earlier.spell === timer.spell);
      return cooldownBadgeElement(timer, badgePlace(card, timer.spell, marksBefore.length), gameTimeSeconds);
    }),
  );
  return element;
}

/**
 * Return an enemy's own line on the Rift: role, champion and R, level, item gold, the death timer
 * and, beneath, the marked spells.
 */
function riftRowElement(
  card: PlayerCard,
  nameElement: HTMLElement,
  markedSpellsElement: HTMLElement | null,
  gameTimeSeconds: number,
  isGlance: boolean,
): HTMLElement {
  const row = document.createElement("div");
  row.className = "enemy-row";
  row.dataset["dead"] = card.is_dead ? "true" : "false";
  row.dataset["role"] = card.role;
  const roleElement = document.createElement("span");
  roleElement.className = "enemy-role";
  roleElement.dataset["confidence"] = card.role_confidence;
  const roleName = ROLE_SHORT_NAMES[card.role] ?? "";
  roleElement.textContent = card.role_confidence === "guess" && roleName !== "" ? `${roleName}?` : roleName;
  const ultimateText = formatUltimateRank(card.ultimate_rank);
  if (ultimateText !== null) {
    const ultimateElement = document.createElement("span");
    ultimateElement.className = "enemy-ultimate";
    ultimateElement.dataset["rank"] = String(card.ultimate_rank);
    ultimateElement.textContent = ultimateText;
    nameElement.append(" ", ultimateElement);
  }
  const levelElement = document.createElement("span");
  levelElement.className = "enemy-level";
  levelElement.textContent = String(card.level);
  const goldElement = document.createElement("span");
  goldElement.className = "enemy-gold";
  goldElement.textContent = card.item_gold === null || isGlance ? "" : formatGold(card.item_gold);
  row.append(roleElement, nameElement, levelElement, goldElement);
  const respawnsAtSeconds = card.respawns_at_game_time_seconds;
  if (card.is_dead && respawnsAtSeconds !== null) {
    const respawnElement = document.createElement("span");
    respawnElement.className = "enemy-respawn";
    respawnElement.textContent = formatCountdown(respawnsAtSeconds - gameTimeSeconds);
    row.append(respawnElement);
  }
  if (markedSpellsElement !== null) {
    row.append(markedSpellsElement);
  }
  return row;
}

/**
 * Return the row that draws one enemy: their own line, as the map has it, and while the key is
 * held the spell buttons and the lines under it. Off the Rift those lines show only with "Detailed
 * enemy rows" on, and without the rank and record, which are the Rift's.
 */
function enemyRowElement(
  card: PlayerCard,
  gameTimeSeconds: number,
  cooldowns: readonly CooldownTimer[],
  junglePaths: readonly JunglePath[],
  hasMarkButtons: boolean,
  isDetailed: boolean,
  isGlance: boolean,
  isOnTheRift: boolean,
): HTMLElement {
  const ownLineElement = isOnTheRift ? riftRowElement : numberedRowElement;
  const row = ownLineElement(
    card,
    enemyNameElement(card),
    cooldownsElement(card, runningCooldownsOf(card, cooldowns, gameTimeSeconds), gameTimeSeconds),
    gameTimeSeconds,
    isGlance,
  );
  // At a glance the row ends here: who, their R, their level, a respawn and the marked spells.
  if (isGlance) {
    return row;
  }
  // A dead enemy casts nothing, so their row has no buttons until they are back.
  const markButtons = hasMarkButtons && !card.is_dead ? markButtonsElement(card) : null;
  if (markButtons !== null) {
    row.append(markButtons);
  }
  if (!isOnTheRift && !isDetailed) {
    return row;
  }
  const intelText = card.intel === null || !isOnTheRift ? null : formatIntel(card.intel);
  // Focused rows, the default, keep only what may change a decision now (the owner, after a game:
  // "a lot of it is useless 90% of the time"); "Detailed enemy rows" shows every line.
  const isIntelShown =
    intelText !== null &&
    (isDetailed || (gameTimeSeconds < INTEL_SHOWN_UNTIL_SECONDS && intelText !== UNRANKED_TEXT));
  if (card.intel !== null && isIntelShown) {
    const intelElement = document.createElement("span");
    intelElement.className = "enemy-intel";
    intelElement.dataset["offRole"] = card.intel.is_off_role ? "true" : "false";
    intelElement.textContent = intelText;
    row.append(intelElement);
  }
  const numbersElement = isDetailed ? enemyNumbersElement(card) : null;
  if (numbersElement !== null) {
    row.append(numbersElement);
  }
  const powerLevelText =
    card.level_estimate === null ? null : formatPowerLevelSoon(card.level_estimate, gameTimeSeconds);
  if (powerLevelText !== null) {
    const powerLevelElement = document.createElement("span");
    powerLevelElement.className = "enemy-power-level";
    powerLevelElement.textContent = powerLevelText;
    row.append(powerLevelElement);
  }
  const junglePath = junglePaths.find((path) => path.champion_name === card.champion_name);
  const junglePathText = junglePath === undefined ? null : formatJunglePath(junglePath, gameTimeSeconds);
  if (junglePathText !== null) {
    const pathElement = document.createElement("span");
    pathElement.className = "enemy-jungle-path";
    pathElement.textContent = junglePathText;
    row.append(pathElement);
  }
  // A laner in their lane is where the player expects them; their likely place is news only for the
  // jungler and a laner who roams.
  const isLocationShown = isDetailed || card.role === "JUNGLE" || card.is_roaming;
  const locationText = card.location === null || !isLocationShown ? null : formatLocation(card.location);
  if (locationText !== null) {
    const locationElement = document.createElement("span");
    locationElement.className = "enemy-location";
    locationElement.textContent = locationText;
    row.append(locationElement);
  }
  const lastClueText =
    card.last_clue === null || card.is_dead ? null : formatLastClue(card.last_clue, gameTimeSeconds);
  if (lastClueText !== null) {
    const clueElement = document.createElement("span");
    clueElement.className = "enemy-seen";
    clueElement.dataset["kind"] = card.last_clue?.kind ?? "";
    clueElement.textContent = lastClueText;
    row.append(clueElement);
  }
  const lastBackText = card.last_back === null ? null : formatLastBack(card.last_back, gameTimeSeconds);
  if (lastBackText !== null) {
    const backElement = document.createElement("span");
    backElement.className = "enemy-back";
    backElement.textContent = lastBackText;
    row.append(backElement);
  }
  const nextItem = card.next_item;
  // Their next item is news when they can likely buy it now, and not a guess.
  const isNextItemShown =
    nextItem !== null &&
    (isDetailed ||
      (nextItem.likelihood >= LIKELY_NEXT_ITEM &&
        nextItem.chance_to_afford !== null &&
        nextItem.chance_to_afford >= LIKELY_TO_AFFORD));
  if (card.next_item !== null && isNextItemShown) {
    const nextItemElement = document.createElement("span");
    nextItemElement.className = "enemy-next-item";
    const chance = card.next_item.chance_to_afford;
    nextItemElement.dataset["likely"] = chance !== null && chance >= LIKELY_TO_AFFORD ? "true" : "false";
    nextItemElement.textContent = formatNextItem(card.next_item);
    row.append(nextItemElement);
  }
  return row;
}

/**
 * Return the badge of one marked spell: its picture and the time until it is back. An ultimate, and
 * a spell whose picture is not there, has its label instead: "R 1:05".
 */
function cooldownBadgeElement(timer: CooldownTimer, place: string, gameTimeSeconds: number): HTMLElement {
  const badge = document.createElement("span");
  badge.className = "cooldown-badge";
  badge.dataset["spell"] = timer.spell;
  const picture = spellPictureElement(place, timer.picture_id, timer.spell_name);
  const timeText = formatCountdown(timer.ready_at_game_time_seconds - gameTimeSeconds);
  badge.append(...(picture === null ? [`${timer.label} ${timeText}`] : [picture, timeText]));
  return badge;
}

/**
 * Return one team's cards as the overlay shows them: in role order on the Rift; off it, as the game
 * lists them and with no role, since ARAM and the other maps have no lanes (the owner: "when in
 * aram there is no bot jg top etc positions").
 */
function teamCards(state: OverlayState, side: PlayerCard["side"]): PlayerCard[] {
  const cards = state.players.filter((card) => card.side === side);
  if (!state.is_summoners_rift) {
    return cards.map((card) => ({ ...card, role: "", role_confidence: "unknown" }));
  }
  return [...cards].sort((first, second) => roleRank(first) - roleRank(second));
}

/** Return a card's place in role order, unknown roles last. */
function roleRank(card: PlayerCard): number {
  const rank = ROLE_ORDER.indexOf(card.role);
  return rank === -1 ? ROLE_ORDER.length : rank;
}

const DEFENSIVE_STAT_NAMES: Readonly<Record<YouPanel["defenses"][number]["stat"], string>> = {
  armor: "Armor",
  magic_resist: "MR",
  health: "HP",
};
// Gold held this long, or longer, is shown.
const HOLDING_SHOWN_SECONDS = 30;
// The player's creep score a minute, kept up until 10:00, gives their creep score then.
const MINUTES_TO_TEN = 10;

/** Return which defensive stat buys the most against their damage: "Armor 1.8× MR · their damage 70% physical". */
export function formatDefenses(panel: YouPanel): string | null {
  const [best, second] = panel.defenses;
  if (best === undefined || second === undefined || panel.enemy_physical_share === null) {
    return null;
  }
  const physicalText = `their damage ${String(Math.round(panel.enemy_physical_share * PERCENT))}% physical`;
  const secondValue = second.effective_health_per_hundred_gold;
  const ratioText =
    secondValue > 0
      ? `${(best.effective_health_per_hundred_gold / secondValue).toFixed(1)}\u00d7 ${DEFENSIVE_STAT_NAMES[second.stat]}`
      : `over ${DEFENSIVE_STAT_NAMES[second.stat]}`;
  return `${DEFENSIVE_STAT_NAMES[best.stat]} ${ratioText} \u00b7 ${physicalText}`;
}

/** Return how long the player has held their gold, "1.5k held 2:10", once it is worth saying. */
export function formatHolding(panel: YouPanel): string | null {
  const heldSeconds = panel.holding_gold_seconds;
  if (heldSeconds === null || heldSeconds < HOLDING_SHOWN_SECONDS) {
    return null;
  }
  return `${formatThousands(panel.unspent_gold)} held ${formatCountdown(heldSeconds)}`;
}

/** Return the player's creep score pace: "CS 7.2/min · your usual 6.4". */
export function formatCreepPace(panel: YouPanel): string | null {
  const pace = panel.creep_score_per_minute;
  if (pace === null) {
    return null;
  }
  const usual = panel.usual_creep_score_per_minute;
  const usualText = usual === null ? "" : ` \u00b7 your usual ${usual.toFixed(1)}`;
  return `CS ${pace.toFixed(1)}/min${usualText}`;
}

/**
 * Return the lane opponent's usual numbers at 10:00 beside the player's pace for then:
 * "Zed at 10:00 ~78 CS 3.5k · you ~72".
 */
export function formatLaneOpponent(panel: YouPanel): string | null {
  const opponent = panel.lane_opponent;
  if (opponent === null) {
    return null;
  }
  const pace = panel.creep_score_per_minute;
  const paceText = pace === null ? "" : ` \u00b7 you ~${String(Math.round(pace * MINUTES_TO_TEN))}`;
  return `${opponent.champion_name} at 10:00 ~${String(Math.round(opponent.ten_minute_creep_score))} CS ${formatThousands(opponent.ten_minute_gold)}${paceText}`;
}

/**
 * Draw the You panel: what to build against them, gold held, creep score pace, the opponent. Off
 * the Rift, what their damage is in place of what to build, for a Mayhem build follows its augments,
 * and no pace: creep score is no measure of how such a game goes.
 */
function renderYouPanel(): void {
  const panelElement = requireElement("you-panel");
  const received = latestReceivedState;
  const panel =
    received !== null &&
    received.state.is_game_running &&
    received.state.preferences.show_you_panel &&
    areDetailsShown(received.state)
      ? received.state.you
      : null;
  const isOnTheRift = received?.state.is_summoners_rift !== false;
  const lines: [string, string | null][] =
    panel === null
      ? []
      : [
          ["you-defenses", isOnTheRift ? formatDefenses(panel) : formatTheirDamage(panel.enemy_physical_share)],
          ["you-holding", formatHolding(panel)],
          ["you-pace", isOnTheRift ? formatCreepPace(panel) : null],
          ["you-opponent", formatLaneOpponent(panel)],
        ];
  const shownLines = lines.filter((line): line is [string, string] => line[1] !== null);
  panelElement.hidden = shownLines.length === 0;
  panelElement.replaceChildren(
    ...shownLines.map(([className, lineText]) => {
      const lineElement = document.createElement("div");
      lineElement.className = className;
      lineElement.textContent = lineText;
      return lineElement;
    }),
  );
}

/** Return a card without the estimates the player chose not to see; the exact facts stay. */
function withoutEstimates(card: PlayerCard): PlayerCard {
  return { ...card, gold: null, level_estimate: null, last_back: null, next_item: null, last_clue: null, location: null };
}

// When the enemy strip is taller than the room it has, lines are left out until it fits: first of
// the rows, a kind at a time in this order, then of what the strip opens with. Each enemy's own
// line, their marked spells and the buttons to mark them always stay.
const ENEMY_LINE_DROP_ORDER: readonly string[] = [
  ".enemy-seen",
  ".enemy-jungle-path",
  ".enemy-next-item",
  ".enemy-intel",
  ".enemy-back",
  ".enemy-location",
  // Late, for a player who has it on asked for it: only "Detailed enemy rows" shows this line.
  ".enemy-numbers",
  ".enemy-power-level",
];
const ENEMY_STRIP_HEADER_DROP_ORDER: readonly string[] = [
  ".ward-list",
  ".camp-timers",
  ".gold-lead",
  ".items",
  ".fight-chance",
  ".win-chance",
];

/** Return when a row loses a line of a kind: a dead enemy's first, the jungler's last. */
function rowDropRank(row: HTMLElement): number {
  if (row.dataset["dead"] === "true") {
    return 0;
  }
  return row.dataset["role"] === "JUNGLE" ? 2 : 1;
}

/** Return the strip's lines that may be left out, the first to go first. */
function linesInDropOrder(strip: HTMLElement): HTMLElement[] {
  // Between two laners, the lower in the strip first.
  const rows = [...strip.querySelectorAll<HTMLElement>(".enemy-row")]
    .reverse()
    .sort((first, second) => rowDropRank(first) - rowDropRank(second));
  const rowLines = ENEMY_LINE_DROP_ORDER.flatMap((lineSelector) =>
    rows.flatMap((row) => [...row.querySelectorAll<HTMLElement>(lineSelector)]),
  );
  const headerLines = ENEMY_STRIP_HEADER_DROP_ORDER.flatMap((lineSelector) => [
    ...strip.querySelectorAll<HTMLElement>(lineSelector),
  ]);
  return [...rowLines, ...headerLines];
}

/**
 * Leave lines out of the enemy strip, one at a time, until it is no taller than the room it has
 * once moved up (`enemyStripRoomPixels`). With every setting that shows more turned on, five
 * enemies' rows are taller than a 1440-point window has room for between League's kill feed and
 * its minimap, and the last enemies were drawn under the minimap layer or past the window's
 * bottom edge.
 */
function dropLinesUntilTheEnemyStripFits(strip: HTMLElement): void {
  const roomPixels = enemyStripRoomPixels();
  for (const line of linesInDropOrder(strip)) {
    if (strip.getBoundingClientRect().height <= roomPixels) {
      return;
    }
    line.remove();
  }
}

/** Draw the enemy strip: each enemy's champion, level and death timer. */
function renderEnemyStrip(nowMilliseconds: number): void {
  const strip = requireElement("enemy-strip");
  const received = latestReceivedState;
  const gameTimeSeconds = received === null ? null : currentGameTimeSeconds(received, nowMilliseconds);
  if (received === null || !received.state.is_game_running || gameTimeSeconds === null) {
    strip.hidden = true;
    strip.replaceChildren();
    forgetMissedPictures();
    return;
  }
  const areEstimatesShown = received.state.preferences.show_enemy_estimates;
  const enemyCards = teamCards(received.state, "enemy").map((card) =>
    areEstimatesShown ? card : withoutEstimates(card),
  );
  loadTheSpellPictures(enemyCards);
  const isGlance = !areDetailsShown(received.state);
  const isOnTheRift = received.state.is_summoners_rift;
  // At a glance off the Rift, only who has a marked spell running: League's own Tab has the names
  // and the levels, and the count at the top says who is down.
  const shownCards =
    isGlance && !isOnTheRift
      ? enemyCards.filter(
          (card) => runningCooldownsOf(card, received.state.cooldowns, gameTimeSeconds).length > 0,
        )
      : enemyCards;
  strip.hidden = shownCards.length === 0;
  // While the widgets are being moved, a press drags the strip, so it shows no buttons; at a
  // glance there are none either, so the overlay takes no click, not even a right click to move.
  const hasMarkButtons = received.state.preferences.click_to_mark && !isEditingLayout() && !isGlance;
  const rows = shownCards.map((card) =>
    enemyRowElement(
      card,
      gameTimeSeconds,
      received.state.cooldowns,
      areEstimatesShown ? received.state.jungle_paths : [],
      hasMarkButtons,
      received.state.preferences.detailed_enemy_rows,
      isGlance,
      isOnTheRift,
    ),
  );
  if (isGlance) {
    strip.replaceChildren(...rows);
    dropLinesUntilTheEnemyStripFits(strip);
    return;
  }
  const campTimersText = areEstimatesShown
    ? formatCampTimers(received.state.camp_timers, gameTimeSeconds)
    : null;
  const campElements: HTMLElement[] = [];
  if (campTimersText !== null) {
    const campElement = document.createElement("div");
    campElement.className = "camp-timers";
    campElement.textContent = campTimersText;
    campElements.push(campElement);
  }
  const wardsText = areEstimatesShown
    ? formatEnemyWards(received.state.control_wards, gameTimeSeconds)
    : null;
  if (wardsText !== null) {
    const wardsElement = document.createElement("div");
    wardsElement.className = "camp-timers ward-list";
    wardsElement.textContent = wardsText;
    campElements.push(wardsElement);
  }
  strip.replaceChildren(...leadElements(received.state), ...campElements, ...rows);
  dropLinesUntilTheEnemyStripFits(strip);
}

/** Return the element that draws one callout. */
function calloutElement(callout: Callout): HTMLElement {
  const element = document.createElement("div");
  element.className = "callout";
  element.dataset["calloutId"] = callout.callout_id;
  element.dataset["kind"] = callout.kind;
  element.textContent = callout.text;
  return element;
}

/**
 * Draw the callouts still to be shown. Each element is kept from one render to the next by its id,
 * so that its entrance plays once and not at every render.
 */
function renderCallouts(nowMilliseconds: number): void {
  const list = requireElement("callouts");
  const received = latestReceivedState;
  const gameTimeSeconds = received === null ? null : currentGameTimeSeconds(received, nowMilliseconds);
  const shownCallouts =
    received === null || gameTimeSeconds === null || !received.state.is_game_running
      ? []
      : received.state.callouts.filter(
          (callout) =>
            callout.shown_until_game_time_seconds > gameTimeSeconds &&
            !OFF_SCREEN_CALLOUT_KINDS.has(callout.kind) &&
            received.state.preferences.show_callouts &&
            (callout.kind !== "suggestion" || received.state.preferences.show_suggestions),
        );
  // Spoken as it first comes, shown or held back; kept on screen, it is not spoken again. Only
  // the callouts worth a look away are spoken.
  const currentIds = new Set(shownCallouts.map((callout) => callout.callout_id));
  for (const spokenId of spokenCalloutIds) {
    if (!currentIds.has(spokenId)) {
      spokenCalloutIds.delete(spokenId);
    }
  }
  for (const callout of shownCallouts) {
    if (!spokenCalloutIds.has(callout.callout_id)) {
      spokenCalloutIds.add(callout.callout_id);
      if (received?.state.preferences.speak_callouts === true && GLANCE_CALLOUT_KINDS.has(callout.kind)) {
        speak(callout.text);
      }
    }
  }
  // Off the Rift the count at the top says who is down, in one box with one time; the callout is
  // only spoken there, for a player who has callouts spoken.
  const onScreenCallouts = shownCallouts.filter(
    (callout) => received?.state.is_summoners_rift === true || callout.kind !== "numbers_window",
  );
  const visibleCallouts =
    received !== null && !areDetailsShown(received.state)
      ? onScreenCallouts.filter((callout) => GLANCE_CALLOUT_KINDS.has(callout.kind)).slice(-GLANCE_CALLOUT_COUNT)
      : onScreenCallouts;
  const shownIds = new Set(visibleCallouts.map((callout) => callout.callout_id));
  for (const child of Array.from(list.children)) {
    if (child instanceof HTMLElement && !shownIds.has(child.dataset["calloutId"] ?? "")) {
      child.remove();
    }
  }
  const presentIds = new Set(
    Array.from(list.children).map((child) => (child instanceof HTMLElement ? (child.dataset["calloutId"] ?? "") : "")),
  );
  for (const callout of visibleCallouts) {
    if (!presentIds.has(callout.callout_id)) {
      list.append(calloutElement(callout));
    }
  }
}

/** Draw every widget. */
// The map's side in the game's coordinates, which run from the blue team's corner.
const MAP_SIZE_UNITS = 14800;
const SVG_NAMESPACE = "http://www.w3.org/2000/svg";
// An enemy's mark on the minimap: its least radius, and how much more at full chance, in map units.
const MARK_BASE_RADIUS_UNITS = 600;
const MARK_CHANCE_RADIUS_UNITS = 900;
const MARK_LABEL_LENGTH = 3;
const WARD_HALF_SIZE_UNITS = 260;
// A camp's timer on the minimap: its letters' height in map units, and the least they are drawn
// at in the page's points, the size of the smallest text elsewhere on the overlay. At League's
// usual minimap size the map units alone give 6.4 points in a 720-point window.
const CAMP_TIMER_FONT_UNITS = 600;
const SMALLEST_CAMP_TIMER_FONT_POINTS = 10;

/** Return an element of the minimap's drawing. */
function svgElement(name: string, attributes: Readonly<Record<string, string>>): SVGElement {
  const element = document.createElementNS(SVG_NAMESPACE, name);
  for (const [attributeName, value] of Object.entries(attributes)) {
    element.setAttribute(attributeName, value);
  }
  return element;
}

/** Return the minimap's y for the game's: the game's y runs up, the drawing's down. */
function mapY(yPosition: number): string {
  return String(MAP_SIZE_UNITS - yPosition);
}

/** Return the marks of an enemy's likeliest region, sized and shaded by its chance. */
function enemyMarks(card: PlayerCard): SVGElement[] {
  const likeliest = card.location?.regions[0];
  if (likeliest === undefined) {
    return [];
  }
  const circle = svgElement("circle", {
    cx: String(likeliest.x_position),
    cy: mapY(likeliest.y_position),
    r: String(MARK_BASE_RADIUS_UNITS + MARK_CHANCE_RADIUS_UNITS * likeliest.chance),
    class: "minimap-enemy",
    "fill-opacity": String(0.25 + 0.5 * likeliest.chance),
    "data-champion": card.champion_name,
  });
  const label = svgElement("text", {
    x: String(likeliest.x_position),
    y: mapY(likeliest.y_position),
    class: "minimap-label",
  });
  label.textContent = card.champion_name.slice(0, MARK_LABEL_LENGTH);
  return [circle, label];
}

/**
 * Draw the minimap layer where League's minimap is: each unseen enemy's likely region, camps and
 * wards.
 */
function renderMinimap(nowMilliseconds: number): void {
  const minimap = requireElement("minimap");
  const received = latestReceivedState;
  const gameTimeSeconds = received === null ? null : currentGameTimeSeconds(received, nowMilliseconds);
  if (received === null || !received.state.is_game_running || gameTimeSeconds === null) {
    minimap.dataset["layer"] = "off";
    minimap.hidden = true;
    minimap.replaceChildren();
    return;
  }
  const state = received.state;
  // League's minimap off the Rift is another map, which the layer's places do not fit.
  if (!state.preferences.show_minimap || !state.is_summoners_rift) {
    minimap.dataset["layer"] = "off";
    minimap.hidden = true;
    minimap.replaceChildren();
    return;
  }
  // On for this game, also while it has nothing to draw: the enemy strip stays above it.
  minimap.dataset["layer"] = "on";
  const layout = state.minimap ?? { scale: 1, is_flipped: false };
  minimap.style.setProperty("--minimap-scale", String(layout.scale));
  minimap.dataset["side"] = layout.is_flipped ? "left" : "right";
  const drawing = svgElement("svg", { viewBox: `0 0 ${String(MAP_SIZE_UNITS)} ${String(MAP_SIZE_UNITS)}` });
  const enemyCards = state.players.filter((card) => card.side === "enemy" && !card.is_dead);
  const camps = state.camp_timers
    .filter((timer) => timer.respawns_at_game_time_seconds > gameTimeSeconds)
    .map((timer) => {
      const campText = svgElement("text", {
        x: String(timer.x_position),
        y: mapY(timer.y_position),
        class: "minimap-camp",
      });
      campText.textContent = formatCountdown(timer.respawns_at_game_time_seconds - gameTimeSeconds);
      return campText;
    });
  const wards = state.control_wards
    .filter((ward) => ward.side === "enemy")
    .map((ward) =>
      svgElement("rect", {
        x: String(ward.x_position - WARD_HALF_SIZE_UNITS),
        y: String(MAP_SIZE_UNITS - ward.y_position - WARD_HALF_SIZE_UNITS),
        width: String(2 * WARD_HALF_SIZE_UNITS),
        height: String(2 * WARD_HALF_SIZE_UNITS),
        class: "minimap-ward",
        transform: `rotate(45 ${String(ward.x_position)} ${mapY(ward.y_position)})`,
      }),
    );
  // An enemy in sight is on League's own minimap: no likely place is drawn for them. With "jungler
  // and roamers only", neither is a laner likely in their lane.
  const unseenEnemyCards = enemyCards.filter(
    (card) =>
      !card.is_seen && (!state.preferences.minimap_roamers_only || card.role === "JUNGLE" || card.is_roaming),
  );
  drawing.replaceChildren(...camps, ...wards, ...unseenEnemyCards.flatMap(enemyMarks));
  minimap.hidden = drawing.childElementCount === 0;
  minimap.replaceChildren(drawing);
  // Measured once the layer shows: hidden, it has no size.
  const pointsPerUnit = minimap.getBoundingClientRect().width / MAP_SIZE_UNITS;
  const campTimerFontUnits =
    pointsPerUnit > 0
      ? Math.max(CAMP_TIMER_FONT_UNITS, SMALLEST_CAMP_TIMER_FONT_POINTS / pointsPerUnit)
      : CAMP_TIMER_FONT_UNITS;
  drawing.style.setProperty("--minimap-camp-font-size", `${String(campTimerFontUnits)}px`);
}

// A streak this long is a tag in the overview.
const OVERVIEW_STREAK = 3;

/** Return a player's tags in the overview: "One-trick" or "Main", "Off-role", "Won 3". */
function overviewTags(intel: PlayerIntel): string[] {
  const tags: string[] = [];
  if (intel.is_one_trick) {
    tags.push("One-trick");
  } else if (intel.is_main_champion) {
    tags.push("Main");
  }
  if (intel.is_off_role) {
    tags.push("Off-role");
  }
  if (Math.abs(intel.streak) >= OVERVIEW_STREAK) {
    tags.push(`${intel.streak > 0 ? "Won" : "Lost"} ${String(Math.abs(intel.streak))}`);
  }
  return tags;
}

/**
 * Return how many of a team have learned their ultimate, "3 ults learned". "Learned", since their
 * level says no more: whether one is ready is not known.
 */
function learnedUltimatesText(cards: readonly PlayerCard[]): string {
  const learnedCount = cards.filter((card) => card.has_learned_ultimate).length;
  return `${String(learnedCount)} ${learnedCount === 1 ? "ult" : "ults"} learned`;
}

/** Return a player's row in the Rift's overview. */
function overviewRowElement(card: PlayerCard): HTMLElement {
  const row = document.createElement("div");
  row.className = "overview-row";
  row.dataset["champion"] = card.champion_name;
  row.dataset["side"] = card.side;
  const intel = card.intel;
  const recordText =
    intel === null || intel.recent_game_count === 0
      ? ""
      : `${String(intel.recent_win_count)}\u2013${String(intel.recent_game_count - intel.recent_win_count)}`;
  const championRecordText =
    intel === null
      ? ""
      : intel.champion_game_count > 0
        ? `${String(intel.champion_game_count)} games ${String(Math.round((intel.champion_win_count / intel.champion_game_count) * PERCENT))}%`
        : intel.recent_game_count >= GAMES_TO_CALL_A_CHAMPION_NEW
          ? "new on champ"
          : "";
  const cells: [string, string][] = [
    ["overview-role", ROLE_SHORT_NAMES[card.role] ?? ""],
    ["overview-champion", overviewName(card)],
    ["overview-level", String(card.level)],
    ["overview-rank", intel === null || intel.ranked === null ? "" : formatRank(intel.ranked)],
    ["overview-record", recordText],
    ["overview-gold", card.item_gold === null ? "" : formatGold(card.item_gold)],
  ];
  row.append(
    ...cells.map(([className, text]) => {
      const cell = document.createElement("span");
      cell.className = className;
      cell.textContent = text;
      return cell;
    }),
  );
  // The second line: their games and win rate on this champion, then the tags.
  const tagsElement = document.createElement("span");
  tagsElement.className = "overview-tags";
  const championRecordElement = document.createElement("span");
  championRecordElement.className = "overview-champion-record";
  championRecordElement.textContent = championRecordText;
  tagsElement.append(championRecordElement);
  tagsElement.append(
    ...(intel === null ? [] : overviewTags(intel)).map((tag) => {
      const tagElement = document.createElement("span");
      tagElement.className = "overview-tag";
      tagElement.textContent = tag;
      return tagElement;
    }),
  );
  row.append(tagsElement);
  return row;
}

/**
 * Draw the overview of both teams while Tab or Option is held, and only then (the owner, after
 * Mobalytics' "Player Overview": "When tabbed we can show the detailed stats"). On the Rift each
 * player's rank, record, games and win rate on their champion, tags and item gold, and each lane's
 * item-gold lead between the two columns; off it, how often each lately won in the mode being
 * played.
 */
function renderOverview(): void {
  const panel = requireElement("overview");
  const received = latestReceivedState;
  const state = received?.state ?? null;
  if (state === null || !state.is_game_running || !isDetailsKeyHeld) {
    panel.hidden = true;
    panel.replaceChildren();
    return;
  }
  const teams = (["ally", "enemy"] as const).map((side): OverviewTeam => {
    const cards = teamCards(state, side);
    const teamName = side === "ally" ? "Your team" : "Enemy team";
    return {
      side,
      headingText: state.preferences.show_ultimate_count
        ? `${teamName} \u00b7 ${learnedUltimatesText(cards)}`
        : teamName,
      cards,
    };
  });
  panel.dataset["map"] = state.is_summoners_rift ? "rift" : "other";
  const elements = state.is_summoners_rift ? riftOverviewElements(teams) : modeRecordElements(teams);
  panel.hidden = elements.length === 0;
  panel.replaceChildren(...elements);
}

/** Return the Rift's overview: each team's players, and each lane's item-gold lead. */
function riftOverviewElements(teams: readonly OverviewTeam[]): HTMLElement[] {
  const teamElements = teams.map((team) => {
    const column = document.createElement("div");
    column.className = "overview-team";
    column.dataset["side"] = team.side;
    const heading = document.createElement("div");
    heading.className = "overview-heading";
    heading.textContent = team.headingText;
    column.append(heading, ...team.cards.map(overviewRowElement));
    return column;
  });
  const lanes = document.createElement("div");
  lanes.className = "overview-lanes";
  const laneHeading = document.createElement("div");
  laneHeading.className = "overview-heading";
  const cardIn = (side: PlayerCard["side"], role: string): PlayerCard | undefined =>
    teams.find((team) => team.side === side)?.cards.find((card) => card.role === role);
  lanes.append(
    laneHeading,
    ...ROLE_ORDER.map((role) => {
      const ally = cardIn("ally", role);
      const enemy = cardIn("enemy", role);
      const lane = document.createElement("div");
      lane.className = "overview-lane";
      const lead = ally?.item_gold == null || enemy?.item_gold == null ? null : ally.item_gold - enemy.item_gold;
      const shownLead = lead === null ? 0 : shownGoldLead(lead);
      lane.dataset["lead"] = shownLead > 0 ? "ally" : shownLead < 0 ? "enemy" : "even";
      lane.textContent = lead === null ? "" : formatGoldLead(lead);
      return lane;
    }),
  );
  // Read in this order too: your team, the lanes beside it, theirs.
  return [...teamElements.slice(0, 1), lanes, ...teamElements.slice(1)];
}

/**
 * Say on the page whether the engine has gone quiet during a game, which dims the widgets
 * (overlay.css): what they show is then as old as the engine's last word.
 */
function markEngineAway(nowMilliseconds: number): void {
  const isAway =
    latestReceivedState !== null &&
    latestReceivedState.state.is_game_running &&
    engineHeardAtMilliseconds !== null &&
    nowMilliseconds - engineHeardAtMilliseconds > ENGINE_AWAY_AFTER_MILLISECONDS;
  if (isAway) {
    document.body.dataset["engine"] = "away";
  } else {
    delete document.body.dataset["engine"];
  }
}

function render(): void {
  const nowMilliseconds = performance.now();
  markEngineAway(nowMilliseconds);
  renderDragonWidget(nowMilliseconds);
  renderObjectivePills(nowMilliseconds);
  // Before the enemy strip, which ends above the minimap layer when that is on.
  renderMinimap(nowMilliseconds);
  renderEnemyStrip(nowMilliseconds);
  renderCallouts(nowMilliseconds);
  renderYouPanel();
  renderOverview();
  keepCalloutsBesideOverview();
  keepWidgetsInWindow();
  updateRoastCard(latestReceivedState?.state.is_game_running ?? false);
  reportClickRegions();
}

/** Return a message's text read as JSON, or why it could not be. */
function parsedOrProblem(messageText: string): { readonly value: unknown; readonly problem: string | null } {
  try {
    const value: unknown = JSON.parse(messageText);
    return { value, problem: null };
  } catch {
    return { value: null, problem: "not JSON" };
  }
}

// Why the last state left out could not be read, so that a reason is said once and not with
// every state, twice a second.
let lastLeftOutProblem: string | null = null;

/**
 * Say in the console that a state was left out, and why. Such a state comes from an engine of
 * another build than this page's script; the widgets keep the last state they could read, and dim
 * after five seconds as with a stopped engine.
 */
function sayStateLeftOut(problem: string): void {
  if (problem === lastLeftOutProblem) {
    return;
  }
  lastLeftOutProblem = problem;
  console.error(
    `LeagueasyMode: a state from the engine was left out, for the page cannot read it (${problem}). ` +
      "The engine and the page's script are of different builds.",
  );
}

/** Listen to the engine; the browser reconnects by itself when the stream drops. */
function listenToEngine(): void {
  const stateStream = new EventSource(EVENTS_PATH);
  stateStream.addEventListener("message", (message: MessageEvent<string>) => {
    const parsedState = parsedOrProblem(message.data);
    if (!isOverlayState(parsedState.value)) {
      sayStateLeftOut(parsedState.problem ?? overlayStateProblem(parsedState.value) ?? "unknown");
      return;
    }
    lastLeftOutProblem = null;
    const receivedAtMilliseconds = performance.now();
    latestReceivedState = {
      state: parsedState.value,
      receivedAtMilliseconds,
      longestExtrapolationSeconds: longestExtrapolationSeconds(
        latestReceivedState,
        parsedState.value.game_time_seconds,
        receivedAtMilliseconds,
      ),
    };
    engineHeardAtMilliseconds = receivedAtMilliseconds;
    applyLayout(parsedState.value.layout);
    render();
  });
  stateStream.addEventListener(SIGN_OF_LIFE_EVENT, () => {
    engineHeardAtMilliseconds = performance.now();
  });
}

startLayoutEditing();
window.leagueasymodeSetDetailsHeld = (isHeld: boolean): void => {
  isDetailsKeyHeld = isHeld;
  render();
};
listenForMarks(requireElement("enemy-strip"));
listenToEngine();
window.setInterval(render, RENDER_INTERVAL_MILLISECONDS);
