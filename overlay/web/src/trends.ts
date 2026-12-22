/**
 * The trends page: the player's record by champion and by mode, and how the last games compare
 * with all of them, in tables.
 *
 * A page of its own (`/trends.html`), opened from the post-game window. It asks `/trends`, which
 * answers at once with the games read so far and has the engine read the rest, so while some are
 * unread it asks again. Everything a recording says goes on the page as text, never as HTML.
 */

import {
  type GameTrends,
  type TrendGroup,
  type TrendNumbers,
  type TrendRow,
  dayText,
  isGameTrends,
  leftOutText,
  lengthText,
  perMinuteText,
  progressText,
  recordText,
  shareText,
} from "./trends_state.js";

const READING_REFRESH_MILLISECONDS = 1000;
// During a game nothing new is read, so asking often would only cost the engine time.
const WAITING_REFRESH_MILLISECONDS = 15000;
const PERCENT = 100;

/** One of the numbers a trend follows: its name, and how it is read. */
interface Measure {
  readonly name: string;
  readonly valueOf: (numbers: TrendNumbers) => number | null;
  readonly textOf: (value: number | null) => string;
}

const MEASURES: readonly Measure[] = [
  {
    name: "Deaths a minute",
    valueOf: (numbers) => numbers.deaths_per_minute,
    textOf: perMinuteText,
  },
  {
    name: "Damage share",
    valueOf: (numbers) => numbers.damage_share,
    textOf: shareText,
  },
  {
    name: "Kill participation",
    valueOf: (numbers) => numbers.kill_participation,
    textOf: shareText,
  },
];

/** The parts of the page that change while games are read. */
interface TrendsView {
  readonly title: HTMLElement;
  readonly detail: HTMLElement;
  readonly progress: HTMLElement;
  readonly content: HTMLElement;
}

function htmlElement<Name extends keyof HTMLElementTagNameMap>(
  name: Name,
  className: string,
  text?: string,
): HTMLElementTagNameMap[Name] {
  const element = document.createElement(name);
  if (className !== "") {
    element.className = className;
  }
  if (text !== undefined) {
    element.textContent = text;
  }
  return element;
}

function columnHeader(text: string): HTMLElement {
  const cell = htmlElement("th", "", text);
  cell.scope = "col";
  return cell;
}

function rowHeader(text: string): HTMLElement {
  const cell = htmlElement("th", "", text);
  cell.scope = "row";
  return cell;
}

function numberCell(text: string): HTMLElement {
  return htmlElement("td", "summary-number", text);
}

/** Return a table in a box of its own, which scrolls sideways in a window too narrow for it. */
function tableElement(columnNames: readonly string[], rows: readonly HTMLElement[]): HTMLElement {
  const headerRow = htmlElement("tr", "");
  headerRow.append(...columnNames.map(columnHeader));
  const head = htmlElement("thead", "");
  head.append(headerRow);
  const body = htmlElement("tbody", "");
  body.append(...rows);
  const table = htmlElement("table", "trends-table");
  table.append(head, body);
  const box = htmlElement("div", "trends-scroll");
  box.append(table);
  return box;
}

function sectionElement(title: string, ...children: readonly HTMLElement[]): HTMLElement {
  const section = htmlElement("section", "summary-section");
  section.append(htmlElement("h2", "", title), ...children);
  return section;
}

/** Return the averages: a row a number, the last games beside all of them. */
function averagesElement(trends: GameTrends): HTMLElement {
  const { all_games: allGames, last_games: lastGames } = trends;
  const groups = lastGames === null ? [allGames] : [lastGames, allGames];
  const allGamesName = allGames.game_count === 1 ? "Your one game" : `All ${String(allGames.game_count)} games`;
  const rows = MEASURES.map((measure) => {
    const row = htmlElement("tr", "");
    row.append(
      rowHeader(measure.name),
      ...groups.map((group) => numberCell(measure.textOf(measure.valueOf(group)))),
    );
    return row;
  });
  return sectionElement(
    "Averages",
    tableElement(["", ...(lastGames === null ? [] : [lastGames.name]), allGamesName], rows),
    htmlElement(
      "p",
      "trends-note",
      "Damage share: your part of your team's damage to champions. Kill participation: the part of your team's kills you took or helped with. Every mode is counted together here.",
    ),
  );
}

/** Return the record and averages of each group: a row a champion, or a row a mode. */
function groupsElement(title: string, groupName: string, groups: readonly TrendGroup[]): HTMLElement {
  const rows = groups.map((group) => {
    const row = htmlElement("tr", "");
    row.append(
      rowHeader(group.name),
      numberCell(String(group.game_count)),
      numberCell(String(group.win_count)),
      numberCell(String(group.loss_count)),
      ...MEASURES.map((measure) => numberCell(measure.textOf(measure.valueOf(group)))),
    );
    return row;
  });
  const columnNames = [groupName, "Games", "Won", "Lost", ...MEASURES.map((measure) => measure.name)];
  return sectionElement(title, tableElement(columnNames, rows));
}

/** Return a game's number with a bar beside it, against the largest in its column. */
function barCell(measure: Measure, game: TrendRow, largest: number): HTMLElement {
  const value = measure.valueOf(game);
  const bar = htmlElement("span", "trends-bar");
  bar.style.width = `${String(value === null || largest === 0 ? 0 : Math.round((value / largest) * PERCENT))}%`;
  const track = htmlElement("span", "trends-track");
  // The number beside it says the same.
  track.setAttribute("aria-hidden", "true");
  track.append(bar);
  const measureElement = htmlElement("span", "trends-measure");
  measureElement.append(htmlElement("span", "trends-value", measure.textOf(value)), track);
  const cell = htmlElement("td", "summary-number");
  cell.append(measureElement);
  return cell;
}

/** Return every game, a row each, the newest first. */
function gamesElement(games: readonly TrendRow[]): HTMLElement {
  const largestValues = MEASURES.map((measure) => Math.max(0, ...games.map((game) => measure.valueOf(game) ?? 0)));
  const rows = games.map((game) => {
    const row = htmlElement("tr", "");
    const result = htmlElement("td", "trends-result", game.has_won ? "Won" : "Lost");
    result.dataset["result"] = game.has_won ? "win" : "loss";
    row.append(
      htmlElement("td", "summary-number trends-day", dayText(game.started_at)),
      htmlElement("td", "", game.champion),
      htmlElement("td", "", game.mode),
      result,
      numberCell(lengthText(game.duration_seconds)),
      // A lone game's bars would all be full, and compare with nothing.
      ...MEASURES.map((measure, index) =>
        games.length > 1
          ? barCell(measure, game, largestValues[index] ?? 0)
          : numberCell(measure.textOf(measure.valueOf(game))),
      ),
    );
    return row;
  });
  const columnNames = [
    "Day",
    "Champion",
    "Mode",
    "Result",
    "Length",
    ...MEASURES.map((measure) => measure.name),
  ];
  return sectionElement("Every game", tableElement(columnNames, rows));
}

/** Draw the page's header, and return the parts that each answer fills. */
function renderFrame(root: HTMLElement): TrendsView {
  const title = htmlElement("h1", "summary-result", "Trends");
  const detail = htmlElement("p", "summary-detail");
  const progress = htmlElement("p", "trends-progress");
  progress.setAttribute("role", "status");
  const link = htmlElement("a", "page-link", "Last game");
  link.href = "/summary.html";
  const header = htmlElement("header", "summary-header");
  header.append(title, detail, progress, link);
  const content = htmlElement("div", "");
  root.replaceChildren(header, content);
  return { title, detail, progress, content };
}

function updateView(view: TrendsView, trends: GameTrends): void {
  const hasGames = trends.games.length > 0;
  const leftOut = leftOutText(trends.left_out);
  view.progress.textContent = progressText(trends);
  view.title.textContent = hasGames || trends.unread_count > 0 ? "Trends" : "No games yet";
  view.detail.textContent = hasGames
    ? recordText(trends.all_games)
    : trends.unread_count > 0
      ? ""
      : "Play a game with LeagueasyMode running; it is here a minute or two after it ends.";
  view.content.replaceChildren(
    ...(hasGames
      ? [
          averagesElement(trends),
          groupsElement("By champion", "Champion", trends.by_champion),
          groupsElement("By mode", "Mode", trends.by_mode),
          gamesElement(trends.games),
        ]
      : []),
    ...(leftOut === "" ? [] : [htmlElement("p", "trends-left-out", leftOut)]),
  );
}

async function fetchTrends(): Promise<GameTrends | null> {
  try {
    const response = await fetch("/trends");
    const trends: unknown = response.ok ? await response.json() : null;
    return isGameTrends(trends) ? trends : null;
  } catch {
    return null;
  }
}

/** Ask for the trends, and again while games are still to be read. */
async function refresh(view: TrendsView): Promise<void> {
  const trends = await fetchTrends();
  if (trends === null) {
    view.progress.textContent = "The engine is not running; start LeagueasyMode and open this page again.";
    return;
  }
  updateView(view, trends);
  if (trends.unread_count > 0) {
    window.setTimeout(
      () => {
        void refresh(view);
      },
      trends.is_waiting ? WAITING_REFRESH_MILLISECONDS : READING_REFRESH_MILLISECONDS,
    );
  }
}

async function start(): Promise<void> {
  const root = document.getElementById("trends");
  if (root !== null) {
    await refresh(renderFrame(root));
  }
}

void start();
