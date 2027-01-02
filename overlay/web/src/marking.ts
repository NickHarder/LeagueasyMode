/**
 * Marking a spell with a click, the "Click to mark spells" setting. Each enemy's row gets a button
 * for their Flash, their other summoner spell and their ultimate, the two spells by their picture
 * or, without one, their name; a press posts the mark to the
 * engine as the app's ⌃⌥ shortcuts do, naming the enemy by the same place in the strip. The
 * button then shows what the engine answered: pressed when it took the mark, refused when it did
 * not (no cooldowns for this patch yet, or the engine is away).
 *
 * The overlay lets every click through to the game. Inside the macOS app the page tells the app
 * where the buttons are (`ClickRegions` in the app), and the app takes the clicks on them only,
 * never the keyboard.
 */
import { TAKES_CLICKS_CLASS } from "./roast_card.js";
import { spellPictureElement } from "./spell_pictures.js";
import type { PlayerCard } from "./state.js";

export type MarkedSpell = "flash" | "summoner" | "ultimate";

const MARKS_PATH = "/marks";
const REQUEST_HEADER = "X-LeagueasyMode-Request";
const MARK_REQUEST_VALUE = "mark";
const BUTTON_CLASS = "mark-button";
const ULTIMATE_LABEL = "R";
// How long a button shows the engine's answer: that the mark was taken, before the engine's timer
// replaces it, or that it was refused.
const PRESSED_MILLISECONDS = 600;

/** What the engine answered to a mark, and until when the button shows it, on the page's clock. */
interface ShownAnswer {
  readonly isAccepted: boolean;
  readonly shownUntilMilliseconds: number;
}

// The answers still showing, by enemy and spell. Kept here and not on the button: the rows are
// drawn again every quarter second, and a new button must show what the old one did.
const shownAnswers = new Map<string, ShownAnswer>();

/** Return the name an enemy's spell's answer is kept under. */
function answerKey(enemySlot: number, spell: string): string {
  return `${String(enemySlot)}:${spell}`;
}

/** Show on a button the engine's answer to its last press, while that still shows. */
function showAnswerOn(button: HTMLElement): void {
  const answer = shownAnswers.get(answerKey(Number(button.dataset["enemySlot"]), button.dataset["spell"] ?? ""));
  const isShowing = answer !== undefined && performance.now() < answer.shownUntilMilliseconds;
  delete button.dataset["pressed"];
  delete button.dataset["refused"];
  if (isShowing) {
    button.dataset[answer.isAccepted ? "pressed" : "refused"] = "true";
  }
}

/** Show the engine's answers on every button now on the page. */
function showAnswers(): void {
  for (const button of document.querySelectorAll<HTMLElement>(`.${BUTTON_CLASS}`)) {
    showAnswerOn(button);
  }
}

/** Keep the engine's answer to a mark, and show it on the button for a moment. */
function showAnswer(enemySlot: number, spell: MarkedSpell, isAccepted: boolean): void {
  const key = answerKey(enemySlot, spell);
  const answer: ShownAnswer = { isAccepted, shownUntilMilliseconds: performance.now() + PRESSED_MILLISECONDS };
  shownAnswers.set(key, answer);
  showAnswers();
  window.setTimeout(() => {
    // A later press of the same button has its own answer, and its own moment.
    if (shownAnswers.get(key) === answer) {
      shownAnswers.delete(key);
    }
    showAnswers();
  }, PRESSED_MILLISECONDS);
}

/** Return the buttons that mark one enemy's spells, or null when the enemy has no place to mark. */
export function markButtonsElement(card: PlayerCard): HTMLElement | null {
  const enemySlot = card.enemy_slot;
  const [flash, summonerSpell] = card.marked_spells;
  if (enemySlot === null || flash === undefined || summonerSpell === undefined) {
    return null;
  }
  const buttons: [MarkedSpell, string, string, string | null][] = [
    ["flash", flash.name, flash.name, flash.picture_id],
    ["summoner", summonerSpell.name, summonerSpell.name, summonerSpell.picture_id],
    ["ultimate", ULTIMATE_LABEL, "Ultimate", null],
  ];
  const element = document.createElement("span");
  element.className = "mark-buttons";
  element.replaceChildren(
    ...buttons.map(([spell, label, spellName, pictureId]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = BUTTON_CLASS;
      button.dataset["enemySlot"] = String(enemySlot);
      button.dataset["spell"] = spell;
      button.append(
        spellPictureElement(`button:${String(enemySlot)}:${spell}`, pictureId, spellName) ?? label,
      );
      button.title = `${card.champion_name} used ${spellName}`;
      showAnswerOn(button);
      return button;
    }),
  );
  return element;
}

/** Post a mark to the engine, as the app's shortcuts do, and return whether it took the mark. */
async function postMark(enemySlot: number, spell: MarkedSpell): Promise<boolean> {
  try {
    const response = await fetch(MARKS_PATH, {
      method: "POST",
      headers: { "Content-Type": "application/json", [REQUEST_HEADER]: MARK_REQUEST_VALUE },
      body: JSON.stringify({ enemy_slot: enemySlot, spell }),
    });
    return response.ok;
  } catch {
    // The engine is away: nothing was marked.
    return false;
  }
}

function isMarkedSpell(value: string | undefined): value is MarkedSpell {
  return value === "flash" || value === "summoner" || value === "ultimate";
}

/**
 * Mark on a press of any button in a container, which stays while its rows are drawn again: a
 * press counts as it happens, so a row drawn again before the button is let go loses nothing.
 */
export function listenForMarks(container: HTMLElement): void {
  container.addEventListener("pointerdown", (event) => {
    const target = event.target;
    const button = target instanceof Element ? target.closest<HTMLElement>(`.${BUTTON_CLASS}`) : null;
    if (button === null) {
      return;
    }
    event.preventDefault();
    const enemySlot = Number(button.dataset["enemySlot"]);
    const spell = button.dataset["spell"];
    if (!Number.isInteger(enemySlot) || !isMarkedSpell(spell)) {
      return;
    }
    void postMark(enemySlot, spell).then((isAccepted) => {
      showAnswer(enemySlot, spell, isAccepted);
    });
  });
}

let lastReportedRegions = "";

/**
 * Tell the app where the buttons are, in the page's points from its top left, when that changed;
 * an empty list when there are none, so that the app takes no click at all.
 */
export function reportClickRegions(): void {
  const appHandler = window.webkit?.messageHandlers?.leagueasymodeClickRegions;
  if (appHandler === undefined) {
    return;
  }
  const regions = [...document.querySelectorAll<HTMLElement>(`.${BUTTON_CLASS}, .${TAKES_CLICKS_CLASS}`)]
    .map((button) => button.getBoundingClientRect())
    .filter((rectangle) => rectangle.width > 0 && rectangle.height > 0)
    .map((rectangle) => [
      Math.round(rectangle.left),
      Math.round(rectangle.top),
      Math.round(rectangle.width),
      Math.round(rectangle.height),
    ]);
  const regionsText = JSON.stringify(regions);
  if (regionsText === lastReportedRegions) {
    return;
  }
  lastReportedRegions = regionsText;
  appHandler.postMessage(regionsText);
}
