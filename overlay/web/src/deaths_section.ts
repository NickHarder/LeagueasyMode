/**
 * The player's deaths in the post-game window, off the Rift: how long they were down, which deaths
 * came while their side had fewer alive, and the same count in the games before this one. Between
 * the two comes the card on their team's big leads (`leads_section.ts`).
 *
 * League's end screen counts the deaths alone. The owner chose this page from a mock-up drawn from
 * one of their own games (2027-01-01). The deaths come with the summary; the games before come from
 * `/trends`, which answers at once with the games read so far, so the page asks it again while
 * games it needs are still to be read.
 */

import { formatClock } from "./clock_text.js";
import { leadsElement, tellEarlierOverstays } from "./leads_section.js";
import { htmlElement, sectionElement, svgElement } from "./page_elements.js";
import { type GameSummary, type SummaryDeath, type SummaryMoment } from "./summary_state.js";
import { type GameTrends, type TrendRow, dayText, isGameTrends } from "./trends_state.js";

const SECONDS_PER_MINUTE = 60;
const PERCENT = 100;
const CHART_WIDTH = 726;

const TIMELINE_HEIGHT = 98;
const SPAN_TOP = 18;
const SPAN_HEIGHT = 44;
const SHORTEST_SPAN_WIDTH = 2;
const COUNT_BASELINE = 11;
// A count's width at its size, with the least room between two: one closer is left to the table.
const COUNT_ROOM = 32;
const TICK_BASELINE = 92;
const TICK_STEP_SECONDS = 5 * SECONDS_PER_MINUTE;
// A tick's label this close to the end is drawn to its left.
const TICK_LABEL_HALF_WIDTH = 16;

const BARS_HEIGHT = 124;
const BARS_BASELINE = 100;
const TALLEST_BAR = 74;
const BAR_WIDTH = 38;
const BAR_STEP = 60;
const RESULT_BASELINE = 117;
// The games before this one that are told and drawn: as many as fit beside it, and no fewer than
// say something of what is usual for the player.
const MOST_EARLIER_GAMES = 11;
const FEWEST_EARLIER_GAMES = 3;
const READING_REFRESH_MILLISECONDS = 1000;
// During a game nothing new is read, so asking often would only cost the engine time.
const WAITING_REFRESH_MILLISECONDS = 15000;

/** A game with its deaths while outnumbered counted. */
interface CountedGame extends TrendRow {
  readonly outnumbered_deaths: number;
}

type JsonFetcher = (path: string) => Promise<unknown>;

/**
 * Return the sections on the player's deaths and their team's big leads; none for a game whose
 * deaths are not told.
 *
 * The games before the last one are added once they are known.
 */
export function deathSections(summary: GameSummary, fetchJson: JsonFetcher): HTMLElement[] {
  const { deaths } = summary;
  if (deaths === null) {
    return [];
  }
  const told = htmlElement("p", "deaths-told");
  const section = deathsElement(summary, deaths, told);
  const leadsSection = leadsElement(summary.big_leads);
  void tellEarlierGames(summary.recording_name, fetchJson, (lastGame, earlierGames) => {
    told.append(` ${usualText(earlierGames)}`);
    (leadsSection ?? section).after(earlierGamesElement([...earlierGames, lastGame]));
    const overstayCounts = earlierGames.flatMap((game) => game.overstays ?? []);
    if (leadsSection !== null && overstayCounts.length >= FEWEST_EARLIER_GAMES) {
      tellEarlierOverstays(leadsSection, overstayCounts);
    }
  });
  return leadsSection === null ? [section] : [section, leadsSection];
}

function isOutnumbered(death: SummaryDeath): boolean {
  return death.ally_count < death.enemy_count;
}

/** Return how many were alive on each side, the player's first: "3 v 4". */
function countText(death: SummaryDeath): string {
  return `${String(death.ally_count)} v ${String(death.enemy_count)}`;
}

function countedText(count: number, noun: string): string {
  return `${String(count)} ${noun}${count === 1 ? "" : "s"}`;
}

/** Return the turrets and inhibitors the player's team lost, oldest first. */
function lossesOf(moments: readonly SummaryMoment[]): SummaryMoment[] {
  return moments.filter(
    (moment) => moment.side === "enemy" && (moment.kind === "turret" || moment.kind === "inhibitor"),
  );
}

/** Return the card on the deaths: the sentence, the timeline and the deaths while outnumbered. */
function deathsElement(
  summary: GameSummary,
  deaths: readonly SummaryDeath[],
  told: HTMLElement,
): HTMLElement {
  if (deaths.length === 0) {
    const section = sectionElement("You never died");
    section.classList.add("deaths");
    return section;
  }
  const deadSeconds = deaths.reduce((total, death) => total + death.back_at_seconds - death.died_at_seconds, 0);
  const outnumberedDeaths = deaths.filter(isOutnumbered);
  const outnumberedCount = outnumberedDeaths.length === 0 ? "None" : String(outnumberedDeaths.length);
  told.append(
    `${countedText(deaths.length, "death")}. `,
    htmlElement("strong", "", `${outnumberedCount} came while you were outnumbered.`),
  );
  const losses = lossesOf(summary.moments);
  const section = sectionElement(
    `Dead for ${formatClock(deadSeconds)} of ${formatClock(summary.duration_seconds)}`,
    told,
    timelineElement(deaths, losses, summary.duration_seconds),
    legendElement("deaths-legend", [
      ["outnumbered", "died outnumbered"],
      ["other", "other deaths"],
      ["loss", "your team lost a turret or inhibitor"],
    ]),
    ...(outnumberedDeaths.length > 0 ? [deathsTableElement(outnumberedDeaths, losses)] : []),
  );
  section.classList.add("deaths");
  return section;
}

/** Return what each mark of a drawing stands for, so that color is never alone. */
function legendElement(
  className: string,
  entries: readonly (readonly [string, string])[],
): HTMLElement {
  const legend = htmlElement("div", `chart-legend ${className}`);
  for (const [key, name] of entries) {
    const item = htmlElement("span", "chart-legend-item", name);
    item.dataset["key"] = key;
    legend.append(item);
  }
  return legend;
}

/** Draw the game from its start to its end, with the time the player was down. */
function timelineElement(
  deaths: readonly SummaryDeath[],
  losses: readonly SummaryMoment[],
  durationSeconds: number,
): HTMLElement {
  const figure = htmlElement("figure", "chart deaths-timeline");
  const xOf = (seconds: number): number => (Math.min(seconds, durationSeconds) / durationSeconds) * CHART_WIDTH;
  const svg = svgElement("svg", {
    viewBox: `0 0 ${String(CHART_WIDTH)} ${String(TIMELINE_HEIGHT)}`,
    role: "img",
    "aria-label": `When you were dead: ${deaths.map(deathText).join("; ")}`,
    class: "chart-plot",
  });
  for (let tick = 0; tick <= durationSeconds; tick += TICK_STEP_SECONDS) {
    svg.append(...tickElements(xOf(tick), formatClock(tick)));
  }
  let labelsEndAt = 0;
  for (const death of deaths) {
    const left = xOf(death.died_at_seconds);
    const width = Math.max(SHORTEST_SPAN_WIDTH, xOf(death.back_at_seconds) - left);
    const span = svgElement("rect", {
      x: left,
      y: SPAN_TOP,
      width,
      height: SPAN_HEIGHT,
      rx: 3,
      class: "death-span",
      "data-outnumbered": String(isOutnumbered(death)),
    });
    span.append(titleElement(deathText(death)));
    svg.append(span);
    const middle = Math.min(Math.max(left + width / 2, COUNT_ROOM / 2), CHART_WIDTH - COUNT_ROOM / 2);
    if (isOutnumbered(death) && middle - COUNT_ROOM / 2 >= labelsEndAt) {
      const count = svgElement("text", { x: middle, y: COUNT_BASELINE, class: "death-count" });
      count.textContent = countText(death);
      svg.append(count);
      labelsEndAt = middle + COUNT_ROOM / 2;
    }
  }
  for (const loss of losses) {
    const mark = svgElement("path", {
      d: `M${String(xOf(loss.game_time_seconds) - 5)} ${String(SPAN_TOP + SPAN_HEIGHT + 4)}h10l-5 8z`,
      class: "death-loss",
    });
    mark.append(titleElement(`${formatClock(loss.game_time_seconds)}, ${loss.text}`));
    svg.append(mark);
  }
  figure.append(svg);
  return figure;
}

/** Return a five-minute line of the timeline and its label, which stays inside the drawing. */
function tickElements(x: number, text: string): SVGElement[] {
  const anchor =
    x < TICK_LABEL_HALF_WIDTH ? "start" : x > CHART_WIDTH - TICK_LABEL_HALF_WIDTH ? "end" : "middle";
  const label = svgElement("text", { x, y: TICK_BASELINE, class: "chart-tick", "text-anchor": anchor });
  label.textContent = text;
  return [
    svgElement("line", { x1: x, x2: x, y1: SPAN_TOP, y2: SPAN_TOP + SPAN_HEIGHT, class: "chart-grid" }),
    label,
  ];
}

/** Return what shows while the pointer rests on a mark. */
function titleElement(text: string): SVGElement {
  const title = svgElement("title", {});
  title.textContent = text;
  return title;
}

/** Return a death in words: "8:18 to 8:44, 3 v 4". */
function deathText(death: SummaryDeath): string {
  return `${formatClock(death.died_at_seconds)} to ${formatClock(death.back_at_seconds)}, ${countText(death)}`;
}

/** Return each death while outnumbered in a row: when, who was alive, for how long, what it cost. */
function deathsTableElement(
  deaths: readonly SummaryDeath[],
  losses: readonly SummaryMoment[],
): HTMLElement {
  const table = htmlElement("table", "deaths-table");
  deaths.forEach((death, index) => {
    const row = htmlElement("tr", "");
    row.append(
      htmlElement("td", "", formatClock(death.died_at_seconds)),
      htmlElement("td", "", countText(death)),
      htmlElement("td", "", outnumberedText(death, index === 0)),
      htmlElement("td", "", lostText(losses.filter((loss) => isDuring(loss, death)))),
    );
    table.append(row);
  });
  return table;
}

function isDuring(moment: SummaryMoment, death: SummaryDeath): boolean {
  return moment.game_time_seconds >= death.died_at_seconds && moment.game_time_seconds <= death.back_at_seconds;
}

/**
 * Return for how long the player's side had been the smaller one: a whole sentence in the first
 * row, "4 s" in the next ones, and "21 s: you walked back into it" when it was so at their return.
 */
function outnumberedText(death: SummaryDeath, isFirstRow: boolean): string {
  const seconds = Math.round(death.outnumbered_seconds ?? 0);
  const duration = seconds > 0 ? `${String(seconds)} s` : "under a second";
  const start = isFirstRow ? `outnumbered for ${duration}` : duration;
  if (death.has_come_back_to_it) {
    return `${start}: you walked back into it`;
  }
  return isFirstRow ? `${start} before you died` : start;
}

/** Return what fell while the player was down: "2 turrets and inhibitor lost while you were down". */
function lostText(losses: readonly SummaryMoment[]): string {
  const parts = (["turret", "inhibitor"] as const).flatMap((kind) => {
    const count = losses.filter((loss) => loss.kind === kind).length;
    return count === 0 ? [] : [count === 1 ? kind : countedText(count, kind)];
  });
  return parts.length === 0 ? "" : `${parts.join(" and ")} lost while you were down`;
}

/**
 * Ask `/trends` for the last game and the ones before it, and tell them once all are read.
 *
 * Nothing is told when there are too few, or when the last game is not among the recorded ones.
 */
async function tellEarlierGames(
  recordingName: string,
  fetchJson: JsonFetcher,
  tell: (lastGame: CountedGame, earlierGames: readonly CountedGame[]) => void,
): Promise<void> {
  const trends = await fetchJson("/trends").catch(() => null);
  if (!isGameTrends(trends)) {
    return;
  }
  const games = gamesUpTo(recordingName, trends);
  const lastGame = games[games.length - 1];
  const earlierGames = games.slice(0, -1);
  if (isOneStillToBeRead(games, trends)) {
    window.setTimeout(
      () => {
        void tellEarlierGames(recordingName, fetchJson, tell);
      },
      trends.is_waiting ? WAITING_REFRESH_MILLISECONDS : READING_REFRESH_MILLISECONDS,
    );
  } else if (lastGame !== undefined && earlierGames.length >= FEWEST_EARLIER_GAMES) {
    tell(lastGame, earlierGames);
  }
}

/**
 * Return whether a recording still to be read may hold one of the games to show: while they are
 * too few, any; then the oldest of them, which a build that counts more reads once more, or one that
 * began after it. They are read newest first.
 */
function isOneStillToBeRead(games: readonly CountedGame[], trends: GameTrends): boolean {
  const newestUnreadName = trends.newest_unread_recording_name;
  const oldestGame = games[0];
  return (
    newestUnreadName !== null &&
    (games.length <= MOST_EARLIER_GAMES || oldestGame === undefined || newestUnreadName >= oldestGame.recording_name)
  );
}

/** Return the last game and the games of its mode before it, oldest first; none without it. */
function gamesUpTo(recordingName: string, trends: GameTrends): CountedGame[] {
  const lastGameIndex = trends.games.findIndex((game) => game.recording_name === recordingName);
  const mode = trends.games[lastGameIndex]?.mode;
  return trends.games
    .slice(Math.max(0, lastGameIndex))
    .filter((game): game is CountedGame => game.mode === mode && game.outnumbered_deaths !== null)
    .slice(0, MOST_EARLIER_GAMES + 1)
    .reverse();
}

/** Return what is usual: "Your 11 games before: about 2 in a win, 5 in a loss." */
function usualText(earlierGames: readonly CountedGame[]): string {
  const parts = ([
    [true, "in a win"],
    [false, "in a loss"],
  ] as const).flatMap(([hasWon, words]) => {
    const counts = earlierGames.filter((game) => game.has_won === hasWon).map((game) => game.outnumbered_deaths);
    const total = counts.reduce((sum, count) => sum + count, 0);
    return counts.length === 0 ? [] : [`${String(Math.round(total / counts.length))} ${words}`];
  });
  return `Your ${String(earlierGames.length)} games before: about ${parts.join(", ")}.`;
}

/** Return the card that draws each game's deaths while outnumbered, the last game at the right. */
function earlierGamesElement(games: readonly CountedGame[]): HTMLElement {
  const figure = htmlElement("figure", "chart");
  const svg = svgElement("svg", {
    viewBox: `0 0 ${String(CHART_WIDTH)} ${String(BARS_HEIGHT)}`,
    role: "img",
    "aria-label": `Deaths while outnumbered: ${games
      .map((game) => `${String(game.outnumbered_deaths)} ${resultText(game)}`)
      .join(", ")}`,
    class: "chart-plot",
  });
  const tooltip = htmlElement("div", "chart-tooltip");
  tooltip.hidden = true;
  svg.append(
    svgElement("line", { x1: 0, x2: CHART_WIDTH, y1: BARS_BASELINE, y2: BARS_BASELINE, class: "chart-baseline" }),
  );
  const most = Math.max(1, ...games.map((game) => game.outnumbered_deaths));
  games.forEach((game, index) => {
    const left = index * BAR_STEP;
    const middle = left + BAR_WIDTH / 2;
    const height = (game.outnumbered_deaths / most) * TALLEST_BAR;
    const group = svgElement("g", { class: "earlier-game", "data-result": game.has_won ? "win" : "loss" });
    const value = svgElement("text", { x: middle, y: BARS_BASELINE - height - 6, class: "bar-value" });
    value.textContent = String(game.outnumbered_deaths);
    const result = svgElement("text", { x: middle, y: RESULT_BASELINE, class: "chart-tick", "text-anchor": "middle" });
    result.textContent = game.has_won ? "W" : "L";
    group.append(
      // The whole column answers the pointer, a game without a bar too.
      svgElement("rect", { x: left, y: 0, width: BAR_WIDTH, height: BARS_HEIGHT, class: "bar-target" }),
      svgElement("path", { d: barPath(left, height), class: "bar" }),
      value,
      result,
    );
    group.addEventListener("pointerenter", () => {
      tooltip.replaceChildren(
        htmlElement("div", "chart-tooltip-time", `${game.champion}, ${dayText(game.started_at)}`),
        htmlElement("div", "", `${countedText(game.outnumbered_deaths, "death")} while outnumbered, ${resultText(game)}`),
      );
      tooltip.hidden = false;
      // Shifted by its own share, so that it ends at the chart's edges and never past them.
      const share = `${String((middle / CHART_WIDTH) * PERCENT)}%`;
      tooltip.style.left = share;
      tooltip.style.transform = `translateX(-${share})`;
    });
    group.addEventListener("pointerleave", () => {
      tooltip.hidden = true;
    });
    svg.append(group);
  });
  figure.append(svg, tooltip);
  const section = sectionElement(
    `Deaths while outnumbered: this game and the ${String(games.length - 1)} before it`,
    figure,
    legendElement("earlier-games-legend", [
      ["win", "won"],
      ["loss", "lost"],
    ]),
  );
  section.classList.add("earlier-games");
  return section;
}

function resultText(game: TrendRow): string {
  return game.has_won ? "won" : "lost";
}

/** Return a bar's outline, standing on the baseline with its top corners round. */
function barPath(left: number, height: number): string {
  const radius = Math.min(4, height);
  const top = BARS_BASELINE - height;
  const right = left + BAR_WIDTH;
  return [
    `M${String(left)} ${String(BARS_BASELINE)}V${String(top + radius)}`,
    `Q${String(left)} ${String(top)} ${String(left + radius)} ${String(top)}`,
    `H${String(right - radius)}Q${String(right)} ${String(top)} ${String(right)} ${String(top + radius)}`,
    `V${String(BARS_BASELINE)}Z`,
  ].join("");
}
