/**
 * What the box of who is alive says of a big lead, off the Rift, at its right end: the enemy's next
 * building, that there is time for it, or that the time is up (the owner, 2027-01-02, choosing the
 * words and the look on a board of real moments). Each states a fact that the respawns give and
 * none is an order, for Riot refuses apps that "dictate player decisions" and allows what
 * highlights an important one.
 *
 * The moments are those measured over the owner's 76 games of ARAM: Mayhem in Riot's match history.
 * After "Time for" a building fell or the game ended within 30 seconds 108 times of 144; after
 * "Time's up" your team lost more players than it killed in the next 25 seconds 83 times of 131,
 * against 35 in 100 at an ordinary moment with as many alive. docs/log.md has the rest.
 */
import { aliveOf, buildingMark, buildingToHit, evenAtSeconds, isBetweenTwoTeams, isNextBuildingNamed, isYouDownAt, laterReturnsOf, leadAt, } from "./off_rift.js";
// A building falls to two of you or more; alone you clear no wave and take no turret in time.
const PUSHING_COUNT = 2;
// From this lead there may be time for the inhibitor; for any other building, from all of them dead.
const BIG_LEAD = 3;
// Under this lead the count's box is gone, and with it the time there was for a building.
const SHOWN_LEAD = 2;
// Two of them back hold little, and the third is when a building stops falling: until then there
// have to be at least these seconds, by what the building took in those games.
const DEFENDER_COUNT = 3;
const SECONDS_NEEDED = {
    outer_turret: 20,
    inhibitor_turret: 20,
    inhibitor: 5,
    nexus_turret: 15,
    nexus: 5,
};
// "Time's up" shows from this long before both teams are even until that long after: in those games
// hardly a building fell later than five seconds past it. Said eight seconds before or earlier it
// was right less often.
const TIMES_UP_BEFORE_SECONDS = 5;
const TIMES_UP_AFTER_SECONDS = 6;
// When more of them die, it is taken back once both teams are even this much later than it came at.
const TAKEN_BACK_SECONDS = 3;
/** No lead: what a game begins with. */
export const NO_LEAD = {
    isBuildingNamed: false,
    isOpen: false,
    timelyBase: null,
    timesUpEvenAtSeconds: null,
};
/**
 * Return whether there is time for the next building of a base: at least three ahead for the
 * inhibitor and all of them dead for any other, and the seconds it takes until the third is back.
 * The nexus and its turrets can be hit only while the inhibitor is down, so until that is back too.
 */
function isTimeFor(base, { players, inhibitors, gameTimeSeconds }) {
    const building = base.next_building;
    const thirdReturnSeconds = laterReturnsOf(players, "enemy", gameTimeSeconds)[DEFENDER_COUNT - 1];
    const isBehindTheInhibitor = building === "nexus_turret" || building === "nexus";
    const closesAtSeconds = isBehindTheInhibitor
        ? inhibitors.find((timer) => timer.side === "enemy")?.respawns_at_game_time_seconds
        : undefined;
    const isOpenToYou = aliveOf(players, "enemy", gameTimeSeconds) === 0 ||
        (building === "inhibitor" && leadAt(players, gameTimeSeconds) >= BIG_LEAD);
    return (isOpenToYou &&
        thirdReturnSeconds !== undefined &&
        Math.min(thirdReturnSeconds, closesAtSeconds ?? Infinity) - gameTimeSeconds >= SECONDS_NEEDED[building]);
}
/** Return whether the next building is the one it was: of the two nexus turrets, each is its own. */
function isSameBuilding(before, base) {
    return (before?.next_building === base.next_building &&
        before.nexus_turrets_standing === base.nexus_turrets_standing);
}
/**
 * Return whether the enemy is at the last of their base: the nexus, or the one turret left before
 * it. "Time's up" stays away there: 7 of 19 such moments in those games won within 30 seconds.
 */
function isAtTheLast(base) {
    return (base.next_building === "nexus" ||
        (base.next_building === "nexus_turret" && base.nexus_turrets_standing <= 1));
}
/** Return when both teams are even if "Time's up" still shows or begins to; null if it does not. */
function timesUpEvenAt(before, evenSeconds, gameTimeSeconds) {
    const evenInSeconds = (evenSeconds ?? Infinity) - gameTimeSeconds;
    const shownEvenAtSeconds = before.timesUpEvenAtSeconds;
    if (shownEvenAtSeconds === null) {
        return before.isOpen && evenInSeconds <= TIMES_UP_BEFORE_SECONDS ? evenSeconds : null;
    }
    if (evenInSeconds > TIMES_UP_BEFORE_SECONDS + TAKEN_BACK_SECONDS) {
        return null;
    }
    // Once both teams were even the lead is over, and that moment stays, whoever dies or comes back
    // after it; until then it is as the respawns known now have it.
    const evenAt = shownEvenAtSeconds <= gameTimeSeconds ? shownEvenAtSeconds : evenSeconds;
    return evenAt !== null && gameTimeSeconds - evenAt <= TIMES_UP_AFTER_SECONDS ? evenAt : null;
}
/** Follow a lead by one moment, from what the box said the moment before. */
export function followLead(before, moment) {
    const { players, bases, gameTimeSeconds } = moment;
    const isBuildingNamed = isNextBuildingNamed(players, gameTimeSeconds, before.isBuildingNamed);
    const enemyBase = bases.find((base) => base.side === "enemy");
    // Against a smaller team, as in a custom game, you are ahead with everyone back: no big lead is.
    const isOneOfThemDown = laterReturnsOf(players, "enemy", gameTimeSeconds).length > 0;
    if (enemyBase === undefined || !isBetweenTwoTeams(players) || isYouDownAt(players, gameTimeSeconds)) {
        // A lead that holds while you are dead is still yours to read of when you are back.
        const isOpen = before.isOpen && isOneOfThemDown && leadAt(players, gameTimeSeconds) > 0;
        return { isBuildingNamed, isOpen, timelyBase: null, timesUpEvenAtSeconds: null };
    }
    const evenSeconds = evenAtSeconds(players, gameTimeSeconds);
    const isTimeLeft = (evenSeconds ?? Infinity) - gameTimeSeconds > TIMES_UP_BEFORE_SECONDS;
    const timesUpEvenAtSeconds = timesUpEvenAt(before, evenSeconds, gameTimeSeconds);
    const canPush = aliveOf(players, "ally", gameTimeSeconds) >= PUSHING_COUNT;
    const isTimely = isTimeLeft &&
        timesUpEvenAtSeconds === null &&
        ((isSameBuilding(before.timelyBase, enemyBase) && leadAt(players, gameTimeSeconds) >= SHOWN_LEAD) ||
            (canPush && isTimeFor(enemyBase, moment)));
    // Asked anew rather than of a name that stays: a lead opens where the name would come up now. Not
    // where there is only time for a building: after the end of 17 such leads more of yours than of
    // theirs died 8 times, and fewer 5 times, which says too little to add them.
    const isNewlyNamed = canPush && isNextBuildingNamed(players, gameTimeSeconds, false);
    return {
        isBuildingNamed,
        isOpen: isTimeLeft && isOneOfThemDown && (before.isOpen || isNewlyNamed),
        timelyBase: isTimely ? enemyBase : null,
        timesUpEvenAtSeconds,
    };
}
/** Return what the box says of the lead now; null when it says nothing of it. */
export function leadCall(lead, { players, bases, gameTimeSeconds }) {
    const building = buildingToHit(players, bases, gameTimeSeconds);
    const enemyBase = bases.find((base) => base.side === "enemy");
    if (building === null || enemyBase === undefined) {
        return null;
    }
    if (lead.timesUpEvenAtSeconds !== null && !isAtTheLast(enemyBase)) {
        return { kind: "times_up" };
    }
    if (lead.timelyBase !== null) {
        return { kind: "time_for", building };
    }
    return lead.isBuildingNamed ? { kind: "name", building } : null;
}
/** Return the right end of the count's box: the building, "Time for" it, or "Time’s up". */
export function leadCallElement(call) {
    const element = document.createElement("span");
    element.className = "pill-next";
    element.dataset["call"] = call.kind;
    if (call.kind === "times_up") {
        element.append("Time’s up");
        return element;
    }
    element.append(call.kind === "time_for" ? "Time for " : "", buildingMark(call.building.mark), call.building.nameText);
    return element;
}
