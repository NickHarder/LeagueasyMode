/**
 * Your team's big leads in the post-game window, in ARAM and its Mayhem: what each took, and when
 * you stayed too long after one. The owner chose the card from a picture of one of their own games
 * (2027-01-02), drawn with the overlay's "Time's up", so that the two can be held against each
 * other; for the same reason it says how often you stayed too long in the games before.
 *
 * `leagueasymode/inference/big_leads.py` says what a big lead is and when you stayed too long.
 */

import { formatClock } from "./clock_text.js";
import { htmlElement, sectionElement } from "./page_elements.js";
import { type FallenBuilding, type SummaryLead, type SummaryOverstay } from "./summary_state.js";

const LARGEST_TEAM = 5;
const NEXUS_TURRET_COUNT = 2;
const BOTH = 2;
const NUMBER_WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
const PLACE_WORDS = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"];
const BUILDING_NAMES: Readonly<Record<FallenBuilding, string>> = {
  outer_turret: "outer turret",
  inhibitor_turret: "inhib turret",
  inhibitor: "inhib",
  nexus_turret: "nexus turret",
  nexus: "nexus",
};

/** One line of the card: when, who was alive, what came of it, and what there is to add. */
interface LeadRow {
  readonly atSeconds: number;
  readonly countText: string;
  readonly whatElement: HTMLElement;
  readonly noteText: string;
}

/** Return the card on the big leads; null without one, and where they are not told. */
export function leadsElement(leads: readonly SummaryLead[] | null): HTMLElement | null {
  if (leads === null || leads.length === 0) {
    return null;
  }
  const told = htmlElement("p", "leads-told", leadsText(leads));
  const overstaysText = overstaysTextOf(leads);
  if (overstaysText !== "") {
    told.append(" ", htmlElement("strong", "", overstaysText));
  }
  const table = htmlElement("table", "leads-table");
  for (const row of leads.flatMap(rowsOf)) {
    const line = htmlElement("tr", "");
    const whatCell = htmlElement("td", "");
    whatCell.append(row.whatElement);
    line.append(
      htmlElement("td", "", formatClock(row.atSeconds)),
      htmlElement("td", "", row.countText),
      whatCell,
      htmlElement("td", "", row.noteText),
    );
    table.append(line);
  }
  const overstayCount = leads.filter((lead) => lead.overstay !== null).length;
  const section = sectionElement(
    overstayCount === 0 ? "You never stayed too long" : `You stayed too long ${timesText(overstayCount)}`,
    told,
    table,
  );
  section.classList.add("leads");
  return section;
}

/** Add to the card how often you stayed too long in the games before this one. */
export function tellEarlierOverstays(section: HTMLElement, overstayCounts: readonly number[]): void {
  const total = overstayCounts.reduce((sum, count) => sum + count, 0);
  const stayedText = total === 0 ? "never stayed too long" : `stayed too long ${timesText(total)}`;
  section
    .querySelector(".leads-told")
    ?.append(` In your ${String(overstayCounts.length)} games before you ${stayedText}.`);
}

/** Return a number in words up to ten, and in digits past it. */
function numberText(count: number): string {
  return NUMBER_WORDS[count] ?? String(count);
}

/** Return how often: "once", "twice", "three times". */
function timesText(count: number): string {
  return count === 1 ? "once" : count === BOTH ? "twice" : `${numberText(count)} times`;
}

/** Return parts as a list in words: "a", "a and b", "a, b and c". */
function listText(parts: readonly string[]): string {
  const last = parts[parts.length - 1] ?? "";
  return parts.length < BOTH ? last : `${parts.slice(0, -1).join(", ")} and ${last}`;
}

/** Return how many big leads there were and how many took a building, in a sentence. */
function leadsText(leads: readonly SummaryLead[]): string {
  const [firstLead] = leads;
  const fruitfulCount = leads.filter((lead) => lead.buildings.length > 0).length;
  const start = `Your team had ${numberText(leads.length)} big lead${leads.length === 1 ? "" : "s"}`;
  if (leads.length === 1) {
    const buildingCount = firstLead?.buildings.length ?? 0;
    const takenText = buildingCount === 0 ? "nothing" : buildingCount === 1 ? "a building" : "buildings";
    return `${start} and took ${takenText} with it.`;
  }
  if (fruitfulCount === 0) {
    return `${start} and took nothing with them.`;
  }
  const whichText =
    fruitfulCount < leads.length
      ? `${numberText(fruitfulCount)} of them`
      : leads.length === BOTH
        ? "both"
        : `all ${numberText(leads.length)}`;
  const buildingCount = leads.reduce((sum, lead) => sum + lead.buildings.length, 0);
  return `${start} and took ${buildingCount === 1 ? "a building" : "buildings"} with ${whichText}.`;
}

/** Return after which leads you stayed too long, and what came of it; empty after none. */
function overstaysTextOf(leads: readonly SummaryLead[]): string {
  const places = leads.flatMap((lead, index) =>
    lead.overstay === null ? [] : [`the ${PLACE_WORDS[index] ?? `${String(index + 1)}th`}`],
  );
  const firstOverstay = leads.find((lead) => lead.overstay !== null)?.overstay ?? null;
  if (firstOverstay === null) {
    return "";
  }
  const start = leads.length === 1 ? "You stayed" : `After ${listText(places)} you stayed`;
  const endText =
    places.length === 1 ? diedText(firstOverstay.dead_count) : `you died ${places.length === BOTH ? "both times" : "each time"}`;
  return `${start} until they were back, and ${endText}.`;
}

/** Return how many of your team died, you among them: "three of you died". */
function diedText(deadCount: number): string {
  if (deadCount === 1) {
    return "you died";
  }
  return `${deadCount === LARGEST_TEAM ? "all " : ""}${numberText(deadCount)} of you died`;
}

/** Return the rows of one lead: what it took, and under it what staying too long cost. */
function rowsOf(lead: SummaryLead): LeadRow[] {
  const leadRow: LeadRow = {
    atSeconds: lead.opened_at_seconds,
    countText: countText(lead),
    whatElement: htmlElement("span", "", takenText(lead)),
    noteText: lead.is_game_won ? "game won" : "",
  };
  return lead.overstay === null ? [leadRow] : [leadRow, overstayRow(lead.overstay)];
}

function overstayRow(overstay: SummaryOverstay): LeadRow {
  const seconds = wholeSeconds(overstay.last_death_at_seconds - overstay.began_at_seconds);
  const lostText =
    overstay.buildings_lost.length === 0 ? "" : `, ${listText(buildingTexts(overstay.buildings_lost))} lost`;
  return {
    atSeconds: overstay.began_at_seconds,
    countText: countText(overstay),
    whatElement: htmlElement(
      "strong",
      "",
      `stayed as they came back: ${String(overstay.dead_count)} dead in ${seconds} s`,
    ),
    noteText: `nothing fell${lostText}`,
  };
}

/** Return how many were alive on each side, the player's first: "5 v 1". */
function countText(counted: SummaryLead | SummaryOverstay): string {
  return `${String(counted.ally_count)} v ${String(counted.enemy_count)}`;
}

function wholeSeconds(seconds: number): string {
  return String(Math.max(1, Math.round(seconds)));
}

/** Return what a lead took and how fast: "inhib turret and inhib in 20 s", "nothing fell". */
function takenText(lead: SummaryLead): string {
  if (lead.last_fell_at_seconds === null) {
    return "nothing fell";
  }
  const hasTakenTheNexus = lead.buildings.includes("nexus");
  const names = buildingTexts(lead.buildings).map((name) => (name === BUILDING_NAMES.nexus ? `the ${name}` : name));
  return hasTakenTheNexus
    ? listText(names)
    : `${listText(names)} in ${wholeSeconds(lead.last_fell_at_seconds - lead.opened_at_seconds)} s`;
}

/** Return the names of some buildings, the two nexus turrets told as one: "both nexus turrets". */
function buildingTexts(buildings: readonly FallenBuilding[]): string[] {
  const hasBothTurrets = buildings.filter((building) => building === "nexus_turret").length === NEXUS_TURRET_COUNT;
  return [...new Set(buildings)].map((building) =>
    building === "nexus_turret" && hasBothTurrets ? "both nexus turrets" : BUILDING_NAMES[building],
  );
}
