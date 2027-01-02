/**
 * What the overlay shows off the Rift, in ARAM and its Mayhem, where it differs: one count of who
 * is alive, each enemy by their number, each player's wins in the mode being played, and what
 * their damage is (the owner, 2027-01-01, choosing mock-ups 1, 2, 4 and 5 of six). There are no
 * lanes there, no camps, and no long game between two fights: what is worth a look is who is alive
 * and who is back when. And, since 2027-01-02, what stands of the two bases: the enemy's next
 * building beside a big lead (`big_lead.ts`), and the nexus turrets beside an inhibitor's time.
 */

import { formatCountdown } from "./clock_text.js";
import type { HowlingAbyssBase, PlayerCard } from "./state.js";

// A count shows from a gap of this many players. With one more or one fewer the owner's games
// went much as an even fight.
const NOTABLE_GAP = 2;
// A lead opens the count only when the respawns known then leave it standing this long. Over the 38
// recorded games of ARAM: Mayhem one box a game is gone again within two seconds, and 2.7 without it.
const LEAD_LASTS_SECONDS = 3;
// How long before your return the count you come back to shows. In those games, ten seconds ahead,
// it showed 1.7 times a game and you were at least two behind a second after your return 52 times of
// 64; twenty ahead 53 of 69, five ahead 52 of 60.
const RETURN_SHOWN_SECONDS = 10;
// Who is back this soon after you is taken to come back with you. Counted at your own instant, the
// box was right 52 times of 71: "1 v 5" a moment before an ally stands beside you.
const BACK_TOGETHER_SECONDS = 1;
// The enemy's next building is named from this lead, and from this long until the next of them is
// back: about three times a game in the owner's 38 recorded games of ARAM: Mayhem. What such a
// moment was worth in their games is in docs/log.md, 2027-01-02.
const BUILDING_LEAD = 3;
const BUILDING_SECONDS = 10;
const NEXUS_TURRET_COUNT = 2;
// Arena lists eight teams or more, where "yours against the rest" counts nothing.
const LARGEST_TEAM = 5;
const PERCENT = 100;
const EVEN_SHARE = 0.5;
// From this share one kind is named. Where the line named one in the recorded games it was the larger
// by the end in 449 minutes of 452; under it, calling either the larger was right about as often as
// not.
const NAMED_DAMAGE_SHARE = 0.6;

/** A count of who is alive as its box says it: "Alive", "3 v 1", "even in 0:17". */
export interface AliveCount {
  readonly kind: "alive" | "return";
  readonly beforeText: string;
  readonly countText: string;
  readonly afterText: string;
}

/**
 * Return whether a player is down at a time, going by the respawn known now. The timer decides, not
 * `is_dead`: Karthus, Sion and Kog'Maw act on after they are killed, and League calls them alive
 * until they fall.
 */
function isDownAt(card: PlayerCard, atGameTimeSeconds: number): boolean {
  const respawnsAtSeconds = card.respawns_at_game_time_seconds;
  return respawnsAtSeconds !== null && respawnsAtSeconds > atGameTimeSeconds;
}

/** Return when those of a side who are down at a time are back, the soonest first. */
export function laterReturnsOf(
  players: readonly PlayerCard[],
  side: PlayerCard["side"],
  atGameTimeSeconds: number,
): number[] {
  return players
    .filter((card) => card.side === side && isDownAt(card, atGameTimeSeconds))
    .flatMap((card) => card.respawns_at_game_time_seconds ?? [])
    .sort((earlier, later) => earlier - later);
}

/** Return how many of a side are alive at a time, going by the respawns known now. */
export function aliveOf(players: readonly PlayerCard[], side: PlayerCard["side"], atGameTimeSeconds: number): number {
  return players.filter((card) => card.side === side && !isDownAt(card, atGameTimeSeconds)).length;
}

/** Return how many more of your team than of theirs are alive at a time. */
export function leadAt(players: readonly PlayerCard[], atGameTimeSeconds: number): number {
  return aliveOf(players, "ally", atGameTimeSeconds) - aliveOf(players, "enemy", atGameTimeSeconds);
}

/**
 * Return when your team is no longer ahead, going by the respawns known now: this moment when it is
 * not ahead, and null when it still is with everyone back, as in a custom game of five against two.
 */
export function evenAtSeconds(players: readonly PlayerCard[], gameTimeSeconds: number): number | null {
  const changesSeconds = [
    gameTimeSeconds,
    ...laterReturnsOf(players, "ally", gameTimeSeconds),
    ...laterReturnsOf(players, "enemy", gameTimeSeconds),
  ].sort((earlier, later) => earlier - later);
  return changesSeconds.find((changeSeconds) => leadAt(players, changeSeconds) <= 0) ?? null;
}

/** Return whether the game is between two teams of at most five, as all but Arena are. */
export function isBetweenTwoTeams(players: readonly PlayerCard[]): boolean {
  return (["ally", "enemy"] as const).every((side) => {
    const playerCount = players.filter((card) => card.side === side).length;
    return playerCount > 0 && playerCount <= LARGEST_TEAM;
  });
}

/**
 * Return the count you come back to, while you are dead and close to it: "Back in 0:06", "2 v 5".
 * Who is still down by then counts as down, and who is back by then as alive. Null unless at least
 * two more enemies than allies would be alive.
 */
export function returnCount(players: readonly PlayerCard[], gameTimeSeconds: number): AliveCount | null {
  const yourReturnSeconds = players.find((card) => card.is_you)?.respawns_at_game_time_seconds ?? null;
  if (yourReturnSeconds === null || !isBetweenTwoTeams(players)) {
    return null;
  }
  const remainingSeconds = yourReturnSeconds - gameTimeSeconds;
  const isClose = remainingSeconds > 0 && remainingSeconds <= RETURN_SHOWN_SECONDS;
  const countedAtSeconds = yourReturnSeconds + BACK_TOGETHER_SECONDS;
  if (!isClose || leadAt(players, countedAtSeconds) > -NOTABLE_GAP) {
    return null;
  }
  const allyCount = aliveOf(players, "ally", countedAtSeconds);
  const enemyCount = aliveOf(players, "enemy", countedAtSeconds);
  return {
    kind: "return",
    beforeText: `Back in ${formatCountdown(remainingSeconds)}`,
    countText: `${String(allyCount)} v ${String(enemyCount)}`,
    afterText: "",
  };
}

/**
 * Return how long a lead lasts: "even in 0:17", until both teams have as many alive. Empty when it
 * is over, and when the next of theirs is back for a lead that never ends (a smaller team).
 */
function leadClockText(players: readonly PlayerCard[], gameTimeSeconds: number): string {
  const evenSeconds = evenAtSeconds(players, gameTimeSeconds);
  if (evenSeconds !== null) {
    return evenSeconds > gameTimeSeconds ? `even in ${formatCountdown(evenSeconds - gameTimeSeconds)}` : "";
  }
  const nextBackSeconds = laterReturnsOf(players, "enemy", gameTimeSeconds)[0];
  return nextBackSeconds === undefined ? "" : `next back ${formatCountdown(nextBackSeconds - gameTimeSeconds)}`;
}

/** Return the count of who is alive now, whoever is ahead: "Alive", "3 v 1", "even in 0:17". */
export function aliveCount(players: readonly PlayerCard[], gameTimeSeconds: number): AliveCount {
  const allyCount = aliveOf(players, "ally", gameTimeSeconds);
  const enemyCount = aliveOf(players, "enemy", gameTimeSeconds);
  return {
    kind: "alive",
    beforeText: "Alive",
    countText: `${String(allyCount)} v ${String(enemyCount)}`,
    afterText: leadClockText(players, gameTimeSeconds),
  };
}

/**
 * Return the count while your team is at least two players ahead. Null otherwise; while you are
 * alive and behind nothing shows (the owner did not choose that mock-up).
 *
 * @param isShownAlready Whether the count showed a moment ago. Then it stays until the lead is
 *   gone; a new one has to last a few seconds.
 */
export function leadCount(
  players: readonly PlayerCard[],
  gameTimeSeconds: number,
  isShownAlready: boolean,
): AliveCount | null {
  const enemyReturnsSeconds = laterReturnsOf(players, "enemy", gameTimeSeconds);
  if (
    enemyReturnsSeconds.length === 0 ||
    !isBetweenTwoTeams(players) ||
    leadAt(players, gameTimeSeconds) < NOTABLE_GAP
  ) {
    return null;
  }
  const isLasting = enemyReturnsSeconds
    .filter((returnSeconds) => returnSeconds < gameTimeSeconds + LEAD_LASTS_SECONDS)
    .every((returnSeconds) => leadAt(players, returnSeconds) >= NOTABLE_GAP);
  return isShownAlready || isLasting ? aliveCount(players, gameTimeSeconds) : null;
}

/** A building as the strip names it: the words, and which of the two marks stands before them. */
export interface NamedBuilding {
  readonly nameText: string;
  readonly mark: "turret" | "crystal";
}

/** Return how a building is named, short as the pills beside it are: "inhib turret". */
function namedBuilding(base: HowlingAbyssBase): NamedBuilding {
  switch (base.next_building) {
    case "outer_turret":
      return { nameText: "outer turret", mark: "turret" };
    case "inhibitor_turret":
      return { nameText: "inhib turret", mark: "turret" };
    case "inhibitor":
      return { nameText: "inhib", mark: "crystal" };
    case "nexus_turret":
      return { nameText: base.nexus_turrets_standing > 1 ? "nexus turrets" : "nexus turret", mark: "turret" };
    case "nexus":
      return { nameText: "nexus", mark: "crystal" };
  }
}

/** Return whether you are dead. */
export function isYouDownAt(players: readonly PlayerCard[], gameTimeSeconds: number): boolean {
  return players.some((card) => card.is_you && isDownAt(card, gameTimeSeconds));
}

/**
 * Return whether the enemy's next building is named: from your team at least three players ahead,
 * you alive, and ten seconds or more until the next of their dead is back.
 *
 * @param isNamedAlready Whether it was a moment ago. Then it stays so until the lead is under
 *   three, also through a death of yours, while which it does not show (`buildingToHit`).
 */
export function isNextBuildingNamed(
  players: readonly PlayerCard[],
  gameTimeSeconds: number,
  isNamedAlready: boolean,
): boolean {
  if (leadAt(players, gameTimeSeconds) < BUILDING_LEAD) {
    return false;
  }
  // With none of them dead, as in a custom game of five against two, there is nothing to name yet.
  const nextBackSeconds = laterReturnsOf(players, "enemy", gameTimeSeconds)[0];
  const isNextBackLater =
    nextBackSeconds !== undefined && nextBackSeconds >= gameTimeSeconds + BUILDING_SECONDS;
  return isNamedAlready || (isNextBackLater && !isYouDownAt(players, gameTimeSeconds));
}

/**
 * Return the enemy's next building; null while you are dead and can hit nothing, and when what
 * stands is not known.
 */
export function buildingToHit(
  players: readonly PlayerCard[],
  bases: readonly HowlingAbyssBase[],
  gameTimeSeconds: number,
): NamedBuilding | null {
  const enemyBase = bases.find((base) => base.side === "enemy");
  return enemyBase === undefined || isYouDownAt(players, gameTimeSeconds)
    ? null
    : namedBuilding(enemyBase);
}

/** Return the mark of a building: a turret, or the crystal of an inhibitor or a nexus. */
export function buildingMark(mark: NamedBuilding["mark"]): HTMLElement {
  const element = document.createElement("span");
  element.className = "building-mark";
  element.dataset["building"] = mark;
  return element;
}

/** Return the two nexus turrets beside an inhibitor's time, those that fell dark and last. */
export function nexusTurretsElement(standingCount: number): HTMLElement {
  const element = document.createElement("span");
  element.className = "nexus-turrets";
  element.role = "img";
  element.ariaLabel = `${standingCount} of ${NEXUS_TURRET_COUNT} nexus turrets standing`;
  for (let place = 0; place < NEXUS_TURRET_COUNT; place += 1) {
    const mark = buildingMark("turret");
    mark.dataset["standing"] = place < standingCount ? "true" : "false";
    element.append(mark);
  }
  return element;
}

/**
 * Return what kind of damage they deal: "92% of their damage is magic", and where neither is much
 * the larger "Their damage: half physical, half magic"; null while unknown.
 */
export function formatTheirDamage(enemyPhysicalShare: number | null): string | null {
  if (enemyPhysicalShare === null) {
    return null;
  }
  const isMostlyPhysical = enemyPhysicalShare >= EVEN_SHARE;
  const largerPercent = Math.round((isMostlyPhysical ? enemyPhysicalShare : 1 - enemyPhysicalShare) * PERCENT);
  return largerPercent >= NAMED_DAMAGE_SHARE * PERCENT
    ? `${String(largerPercent)}% of their damage is ${isMostlyPhysical ? "physical" : "magic"}`
    : "Their damage: half physical, half magic";
}

/** Return an element of a class that says a text. */
function textElement(className: string, text: string): HTMLElement {
  const element = document.createElement("span");
  element.className = className;
  element.textContent = text;
  return element;
}

/**
 * Return an enemy's row: the number ⌃⌥1 to 5 picks them by, their name, the spells marked on them
 * and, while the key is held, when they are back.
 *
 * @param nameElement Their name, as the Rift's rows have it.
 * @param markedSpellsElement Their running spells' badges; null without one.
 * @param isGlance Whether the key is not held.
 */
export function numberedRowElement(
  card: PlayerCard,
  nameElement: HTMLElement,
  markedSpellsElement: HTMLElement | null,
  gameTimeSeconds: number,
  isGlance: boolean,
): HTMLElement {
  const row = document.createElement("div");
  row.className = "enemy-row";
  row.dataset["numbered"] = "true";
  const isDown = isDownAt(card, gameTimeSeconds);
  row.dataset["dead"] = isDown ? "true" : "false";
  const timesElement = document.createElement("span");
  timesElement.className = "enemy-times";
  if (markedSpellsElement !== null) {
    timesElement.append(markedSpellsElement);
  }
  const respawnsAtSeconds = card.respawns_at_game_time_seconds;
  if (!isGlance && isDown && respawnsAtSeconds !== null) {
    timesElement.append(textElement("enemy-respawn", formatCountdown(respawnsAtSeconds - gameTimeSeconds)));
  }
  row.append(textElement("enemy-number", String(card.enemy_slot ?? "")), nameElement, timesElement);
  return row;
}

/** One team of the overview: whose it is, its heading and its players. */
export interface OverviewTeam {
  readonly side: PlayerCard["side"];
  readonly headingText: string;
  readonly cards: readonly PlayerCard[];
}

/** Return how often a player lately won in this mode, "12 of 21"; empty without a game known. */
function wonInThisModeText(card: PlayerCard): string {
  const record = card.queue_record;
  return record === null || record.recent_game_count === 0
    ? ""
    : `${String(record.recent_win_count)} of ${String(record.recent_game_count)}`;
}

/**
 * Return the overview's teams: each player's name and their recent wins in this mode, with what
 * the numbers are said once, beside the first team. Empty when no player's games are known, for
 * the names alone are on League's own scoreboard.
 */
export function modeRecordElements(teams: readonly OverviewTeam[]): HTMLElement[] {
  if (!teams.some((team) => team.cards.some((card) => wonInThisModeText(card) !== ""))) {
    return [];
  }
  return teams.map((team, teamIndex) => {
    const column = document.createElement("div");
    column.className = "overview-team";
    column.dataset["side"] = team.side;
    const heading = document.createElement("div");
    heading.className = "overview-heading";
    heading.append(textElement("overview-team-name", team.headingText));
    if (teamIndex === 0) {
      heading.append(textElement("overview-measure", "Won in this mode"));
    }
    const rows = team.cards.map((card) => {
      const row = document.createElement("div");
      row.className = "overview-row";
      row.dataset["champion"] = card.champion_name;
      row.dataset["side"] = card.side;
      row.append(
        textElement("overview-champion", overviewName(card)),
        textElement("overview-mode-record", wonInThisModeText(card)),
      );
      return row;
    });
    column.append(heading, ...rows);
    return column;
  });
}

/** Return a player's name in the overview: a friend starred, and yourself named so. */
export function overviewName(card: PlayerCard): string {
  return `${card.champion_name}${card.is_friend ? " \u2605" : ""}${card.is_you ? " (you)" : ""}`;
}
