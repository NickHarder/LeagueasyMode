/**
 * League's own pictures of the summoner spells, which the engine fetches once a patch and serves.
 * They stand where letters would: an F would name a key, and Flash is on whichever its owner likes.
 */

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
        keptPictures.delete(key);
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
  return picture.complete && picture.naturalWidth > 0 ? picture : null;
}
