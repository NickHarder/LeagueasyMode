/**
 * League's own pictures of the summoner spells, which the engine fetches once a patch and serves.
 * They stand where letters would: an F would name a key, and Flash is on whichever its owner likes.
 */

import type { MarkedSpell } from "./marking.js";
import type { PlayerCard } from "./state.js";

const PICTURE_CLASS = "spell-picture";
// How long until a picture that did not come is asked for again: in a patch's first game the engine
// is still fetching them while the page is open. Twice as long each time, up to a minute, for without
// a connection it never gets them, and each request is a line in its log.
const FIRST_ASK_AGAIN_MILLISECONDS = 3000;
const LAST_ASK_AGAIN_MILLISECONDS = 60_000;

// The pictures in use, by where each shows and of what. The rows are drawn again every quarter
// second; the picture itself is kept and moved into the new row, for a new one could blink.
const keptPictures = new Map<string, HTMLImageElement>();
// How often each of them did not come.
const missedCounts = new Map<string, number>();

/** Return whether a picture is there to be drawn. */
function hasCome(picture: HTMLImageElement): boolean {
  return picture.complete && picture.naturalWidth > 0;
}

/** Return a new picture of a spell, which starts loading at once. */
function loadingPicture(key: string, pictureId: string, spellName: string): HTMLImageElement {
  const picture = new Image();
  picture.className = PICTURE_CLASS;
  picture.alt = spellName;
  picture.decoding = "sync";
  picture.draggable = false;
  picture.addEventListener("error", () => {
    const missedCount = missedCounts.get(key) ?? 0;
    missedCounts.set(key, missedCount + 1);
    window.setTimeout(
      () => {
        // Unless another has taken its place since (`forgetMissedPictures`).
        if (keptPictures.get(key) === picture) {
          keptPictures.delete(key);
        }
      },
      Math.min(FIRST_ASK_AGAIN_MILLISECONDS * 2 ** missedCount, LAST_ASK_AGAIN_MILLISECONDS),
    );
  });
  picture.src = `/spell-pictures/${encodeURIComponent(pictureId)}.png`;
  return picture;
}

/**
 * Return the picture of a spell for one place on the page, or null while it has not come: then the
 * spell's letters stand. Asking for a place early has its picture there when it is needed.
 *
 * @param place Where it shows; one picture can be in one place only.
 * @param pictureId Which picture, as the engine names it; null for a spell without one.
 * @param spellName What the picture is of, for whoever cannot see it.
 */
export function spellPictureElement(
  place: string,
  pictureId: string | null,
  spellName: string,
): HTMLImageElement | null {
  if (pictureId === null) {
    return null;
  }
  const key = `${place}:${pictureId}`;
  const picture = keptPictures.get(key) ?? loadingPicture(key, pictureId, spellName);
  keptPictures.set(key, picture);
  return hasCome(picture) ? picture : null;
}

/** Return the place of a marked spell's badge: whose row, which spell, and which mark of it. */
export function badgePlace(card: PlayerCard, spell: MarkedSpell, markIndex: number): string {
  return `badge:${String(card.enemy_slot)}:${spell}:${String(markIndex)}`;
}

/** Return the place of the button that marks a spell: whose row and which spell. */
export function buttonPlace(card: PlayerCard, spell: MarkedSpell): string {
  return `button:${String(card.enemy_slot)}:${spell}`;
}

/**
 * Ask for the pictures of every spell that may be marked, for its badge and its button, so that
 * neither shows letters first: the buttons would move as the player aims at one.
 */
export function loadTheSpellPictures(enemyCards: readonly PlayerCard[]): void {
  for (const card of enemyCards) {
    for (const [index, spell] of (["flash", "summoner"] as const).entries()) {
      const spellToMark = card.marked_spells[index];
      for (const place of [badgePlace(card, spell, 0), buttonPlace(card, spell)]) {
        spellPictureElement(place, spellToMark?.picture_id ?? null, spellToMark?.name ?? "");
      }
    }
  }
}

/**
 * Forget the pictures that did not come, once a game is over: the next game asks as the first did,
 * soon again, for the engine may have them a few seconds into it.
 */
export function forgetMissedPictures(): void {
  missedCounts.clear();
  for (const [key, picture] of keptPictures) {
    if (!hasCome(picture)) {
      keptPictures.delete(key);
    }
  }
}
