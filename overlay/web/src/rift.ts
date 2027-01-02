/**
 * What the overlay shows at a glance on the Rift, and what it adds there: a monster only around its
 * spawn, their jungler dead beside the Dragon, the count of who is alive with what of the enemy's
 * base stands open, and a nexus that can be hit (the owner, 2027-01-02, choosing five ideas drawn
 * on real moments: "remove noise add signal"). Each states a fact that the game gives and none is
 * an order, for Riot refuses apps that "dictate player decisions".
 *
 * Every rule was tried on games it was not made from. Beside a Dragon with their jungler dead the
 * player's team took that Dragon 58 times in 100 and theirs 5; with another of them dead instead,
 * 36 and 16. docs/log.md has the rest.
 */

import { formatCountdown } from "./clock_text.js";
import {
  type AliveCount,
  type NamedBuilding,
  aliveOf,
  isYouDownAt,
  leadAt,
  leadCount,
} from "./off_rift.js";
import type { LaneStructures, OpenNexus, OverlayState, PlayerCard } from "./state.js";

// At a glance a monster shows from this long before its spawn. Dragon stays until it is taken; any
// other goes this long after, when everyone knows that it is up.
const GLANCE_BEFORE_SPAWN_SECONDS = 60;
const GLANCE_AFTER_SPAWN_SECONDS = 60;
// With the key held, one shows from here on, and until it is taken.
const HELD_BEFORE_SPAWN_SECONDS = 90;
// Their jungler is named from this long before the Dragon's spawn, and with at least this long to
// wait for them once it is up.
const JUNGLER_NAMED_BEFORE_SPAWN_SECONDS = 30;
const SHORTEST_JUNGLER_WAIT_SECONDS = 15;
const JUNGLE_ROLE = "JUNGLE";
// Who is alive is counted from here on. Before it a lead opens little: the turrets still stand.
const COUNT_FROM_SECONDS = 14 * 60;

/** What of a state the rules here read. */
export type RiftState = Pick<OverlayState, "dragon" | "open_nexuses" | "players" | "structures">;

/**
 * Return whether a monster shows, by how long it is until its spawn.
 *
 * @param remainingSeconds Until it spawns; under nought once it is up.
 * @param isGlance Whether the key is not held.
 * @param isDragon Whether it is a dragon, which shows until it is taken.
 */
export function isMonsterShown(remainingSeconds: number, isGlance: boolean, isDragon: boolean): boolean {
  if (!isGlance) {
    return isDragon || remainingSeconds <= HELD_BEFORE_SPAWN_SECONDS;
  }
  const isGone = !isDragon && remainingSeconds < -GLANCE_AFTER_SPAWN_SECONDS;
  return remainingSeconds <= GLANCE_BEFORE_SPAWN_SECONDS && !isGone;
}

/** Return a team's jungler, when the game gives the role or it is likely; undefined otherwise. */
function junglerOf(players: readonly PlayerCard[], side: PlayerCard["side"]): PlayerCard | undefined {
  return players.find(
    (card) =>
      card.side === side &&
      card.role === JUNGLE_ROLE &&
      (card.role_confidence === "given" || card.role_confidence === "likely"),
  );
}

/**
 * Return their dead jungler beside the Dragon, "Zyra back 0:23"; null while there is nothing to
 * say. It is said while the Dragon is up or spawns within 30 seconds, more of your team is alive
 * than of theirs, and your jungler and you are. Tried for the Dragon only, so not said of the Elder
 * Dragon, Baron or the Herald.
 *
 * @param isShownAlready Whether it was said a moment ago. Then it stays until they are back or one
 *   of the other conditions ends; a new one has to have 15 seconds left with the Dragon up.
 */
export function deadJunglerText(
  { dragon, players }: RiftState,
  gameTimeSeconds: number,
  isShownAlready: boolean,
): string | null {
  const theirs = junglerOf(players, "enemy");
  const yours = junglerOf(players, "ally");
  const theirReturnSeconds = theirs?.respawns_at_game_time_seconds ?? null;
  if (
    dragon === null ||
    dragon.objective !== "dragon" ||
    theirs === undefined ||
    yours === undefined ||
    theirReturnSeconds === null
  ) {
    return null;
  }
  const spawnsAtSeconds = dragon.spawns_at_game_time_seconds;
  const waitSeconds = theirReturnSeconds - Math.max(gameTimeSeconds, spawnsAtSeconds);
  const isDragonNear = spawnsAtSeconds - gameTimeSeconds <= JUNGLER_NAMED_BEFORE_SPAWN_SECONDS;
  const isSaid =
    isDragonNear &&
    waitSeconds >= (isShownAlready ? 0 : SHORTEST_JUNGLER_WAIT_SECONDS) &&
    theirReturnSeconds > gameTimeSeconds &&
    leadAt(players, gameTimeSeconds) > 0 &&
    aliveOf([yours], "ally", gameTimeSeconds) > 0 &&
    !isYouDownAt(players, gameTimeSeconds);
  return isSaid
    ? `${theirs.champion_name} back ${formatCountdown(theirReturnSeconds - gameTimeSeconds)}`
    : null;
}

/** Return a side's nexus while it can be hit; undefined while it cannot. */
export function openNexusOf(
  openNexuses: readonly OpenNexus[],
  side: OpenNexus["side"],
  gameTimeSeconds: number,
): OpenNexus | undefined {
  return openNexuses.find(
    (nexus) => nexus.side === side && nexus.closes_at_game_time_seconds > gameTimeSeconds,
  );
}

/** Return the words for the enemy's open inhibitors: "bot inhib open", "mid, bot inhibs open". */
function openInhibitorsText(lanes: readonly LaneStructures[]): string {
  const lanesText = lanes.map((lane) => lane.lane).join(", ");
  return `${lanesText} ${lanes.length === 1 ? "inhib" : "inhibs"} open`;
}

/**
 * Return what of the enemy's base can be hit past its turrets: the nexus, or else the inhibitors
 * whose turret is down while they stand. Null while nothing can.
 */
export function openBuilding(
  { open_nexuses: openNexuses, structures }: RiftState,
  gameTimeSeconds: number,
): NamedBuilding | null {
  if (openNexusOf(openNexuses, "enemy", gameTimeSeconds) !== undefined) {
    return { nameText: "nexus open", mark: "crystal" };
  }
  const openLanes = structures.filter((lane) => lane.side === "enemy" && lane.is_inhibitor_exposed);
  return openLanes.length === 0 ? null : { nameText: openInhibitorsText(openLanes), mark: "crystal" };
}

/**
 * Return the count of who is alive while your team is at least two players ahead: from 14:00, and
 * before it only while something of the enemy's base stands open.
 *
 * @param isShownAlready Whether the count showed a moment ago. Then it stays until the lead is
 *   gone.
 */
export function riftLeadCount(
  state: RiftState,
  gameTimeSeconds: number,
  isShownAlready: boolean,
): AliveCount | null {
  const isCounting =
    isShownAlready ||
    gameTimeSeconds >= COUNT_FROM_SECONDS ||
    openBuilding(state, gameTimeSeconds) !== null;
  return isCounting ? leadCount(state.players, gameTimeSeconds, isShownAlready) : null;
}
