/**
 * Moving and sizing the widgets. In edit mode, which the macOS app turns on from its menu ("Edit
 * layout"), each movable widget is outlined and named, even an empty one, and can be dragged; its
 * bottom right corner is a handle that resizes it, as does the scroll wheel over it. Where it is
 * dropped and how big it is go to the engine, which keeps them and sends them back with every
 * state. Escape, the show/hide shortcut or two minutes end it. Out of edit mode the overlay lets
 * every click through to the game, and nothing moves.
 *
 * A widget's place is kept as shares of the overlay's width and height, so it stays put when the
 * overlay changes size, as when League's window does; its size as a share of its usual size. A
 * widget's own size is in points, so a place kept on a large window can be past the edge of a
 * small one: a widget is then shown just inside the window, and its kept place stays as it is.
 */

import {
  MAX_WIDGET_SCALE,
  MIN_WIDGET_SCALE,
  MOVABLE_WIDGETS,
  type MinimapFit,
  type MovableWidget,
  type OverlayLayout,
  type WidgetOffset,
} from "./state.js";

const LAYOUT_PATH = "/layout";
// The header the server asks of a move, which a page elsewhere cannot send.
const REQUEST_HEADER = "X-LeagueasyMode-Request";
const REQUEST_VALUE = "layout";
const EDITING_CLASS = "editing-layout";
// Shares are kept to four decimals: a tenth of a point on the widest screens.
const SHARE_PRECISION = 10_000;
// Sizes are kept to whole points.
const SCALE_PRECISION = 100;
const USUAL_SCALE = 1;
// The handle: this close to a widget's bottom right corner, a drag resizes instead of moving.
const HANDLE_PIXELS = 14;
// Dragging the handle 50 pixels out, right and down together, makes the widget a fifth bigger.
const SCALE_PER_PIXEL = 1 / 250;
// One step of the scroll wheel is 5 points of size.
const SCALE_PER_WHEEL_STEP = 0.05;
// A size set with the wheel is kept once the wheel rests this long.
const WHEEL_SAVE_DELAY_MILLISECONDS = 300;
// The least the callouts stay away from the overview beside them, in pixels.
const CALLOUT_GAP_PIXELS = 8;
// Callouts are never made narrower than this, in pixels: with less room than that beside the
// overview, one of the two was moved there by the player.
const NARROWEST_CALLOUT_PIXELS = 160;

export const WIDGET_ELEMENT_IDS: Readonly<Record<MovableWidget, string>> = {
  objective_strip: "objective-strip",
  callouts: "callouts",
  enemy_strip: "enemy-strip",
  you_panel: "you-panel",
  overview: "overview",
};

export const WIDGET_TITLES: Readonly<Record<MovableWidget, string>> = {
  objective_strip: "Objectives",
  callouts: "Callouts",
  enemy_strip: "Enemy strip",
  you_panel: "You panel",
  overview: "Tab overview",
};

const USUAL_PLACE: WidgetOffset = { x_share: 0, y_share: 0 };
export const USUAL_MINIMAP_FIT: MinimapFit = { scale: 1, x_share: 0, y_share: 0 };

declare global {
  interface Window {
    /** Called by the macOS app when "Edit layout" is turned on or off. */
    leagueasymodeSetEditing?: (isEditing: boolean) => void;
    /** Called by the macOS app's "Reset layout": every widget back in its usual place. */
    leagueasymodeResetLayout?: () => void;
  }
}

let currentOffsets: Partial<Record<MovableWidget, WidgetOffset>> = {};
let currentScales: Partial<Record<MovableWidget, number>> = {};
let currentMinimapFit: MinimapFit = USUAL_MINIMAP_FIT;
let currentOpacity = 1;
let currentHidden: readonly MovableWidget[] = [];
let draggedWidget: MovableWidget | null = null;
let wheelSaveTimer: number | undefined;
// How many changes made on this page the engine has not kept yet. While there is one, a state's
// layout is older than what the page shows, and is not applied: a state arrives twice a second
// during a game, and would put a widget back before its new size or place is saved.
let unsavedChangeCount = 0;
// How far right and down, in pixels, each widget is shown from its place to stay in the window.
type WindowShift = readonly [number, number];
const NO_SHIFT: WindowShift = [0, 0];
let windowShifts: Partial<Record<MovableWidget, WindowShift>> = {};

function shareOf(value: number): number {
  return Math.round(Math.min(1, Math.max(-1, value)) * SHARE_PRECISION) / SHARE_PRECISION;
}

function scaleOf(value: number): number {
  return Math.round(Math.min(MAX_WIDGET_SCALE, Math.max(MIN_WIDGET_SCALE, value)) * SCALE_PRECISION) / SCALE_PRECISION;
}

function currentLayout(): OverlayLayout {
  return { offsets: currentOffsets, scales: currentScales, minimap_fit: currentMinimapFit, opacity: currentOpacity, hidden: currentHidden };
}

function placeWidget(widget: MovableWidget, offset: WidgetOffset): void {
  const element = document.getElementById(WIDGET_ELEMENT_IDS[widget]);
  if (element === null) {
    return;
  }
  const [shiftRight, shiftDown] = windowShifts[widget] ?? NO_SHIFT;
  const isShifted = shiftRight !== 0 || shiftDown !== 0;
  const isUsualPlace = offset.x_share === 0 && offset.y_share === 0;
  const rightText = `${String(offset.x_share * 100)}vw`;
  const downText = `${String(offset.y_share * 100)}vh`;
  element.style.translate = isShifted
    ? `calc(${rightText} + ${String(shiftRight)}px) calc(${downText} + ${String(shiftDown)}px)`
    : isUsualPlace
      ? ""
      : `${rightText} ${downText}`;
}

/** Size a widget, and say its size in its name while editing: "You panel · 120%". */
function sizeWidget(widget: MovableWidget, scale: number): void {
  const element = document.getElementById(WIDGET_ELEMENT_IDS[widget]);
  if (element === null) {
    return;
  }
  const isUsualSize = scale === USUAL_SCALE;
  element.style.scale = isUsualSize ? "" : String(scale);
  element.dataset["movable"] = isUsualSize
    ? WIDGET_TITLES[widget]
    : `${WIDGET_TITLES[widget]} · ${String(Math.round(scale * 100))}%`;
}

/** Fit the minimap layer to League's minimap: its size beside League's, and a nudge. */
function fitMinimap(fit: MinimapFit): void {
  const minimap = document.getElementById("minimap");
  if (minimap === null) {
    return;
  }
  minimap.style.setProperty("--minimap-fit", String(fit.scale));
  const isUsualPlace = fit.x_share === 0 && fit.y_share === 0;
  minimap.style.translate = isUsualPlace ? "" : `${String(fit.x_share * 100)}vw ${String(fit.y_share * 100)}vh`;
}

/**
 * Put each widget where the layout says, at the size it says, but the one being dragged. A layout
 * that arrives while a change made here waits to be kept is left out: the engine sends the kept
 * one with its next state.
 */
export function applyLayout(layout: OverlayLayout): void {
  if (unsavedChangeCount > 0) {
    return;
  }
  showLayout(layout);
}

/** Put each widget where a layout says, at the size it says, but the one being dragged. */
function showLayout(layout: OverlayLayout): void {
  currentOffsets = { ...layout.offsets };
  currentScales = { ...layout.scales };
  currentMinimapFit = layout.minimap_fit;
  currentOpacity = layout.opacity;
  currentHidden = layout.hidden;
  for (const widget of MOVABLE_WIDGETS) {
    showOrHide(widget, layout.hidden.includes(widget));
  }
  fitMinimap(layout.minimap_fit);
  // The widgets' backgrounds and borders fade; their text does not (overlay.css).
  document.documentElement.style.setProperty("--overlay-opacity", String(layout.opacity));
  for (const widget of MOVABLE_WIDGETS) {
    if (widget !== draggedWidget) {
      placeWidget(widget, layout.offsets[widget] ?? USUAL_PLACE);
      sizeWidget(widget, layout.scales[widget] ?? USUAL_SCALE);
    }
  }
}

async function saveLayout(layout: OverlayLayout): Promise<void> {
  try {
    await fetch(LAYOUT_PATH, {
      method: "PUT",
      headers: { "Content-Type": "application/json", [REQUEST_HEADER]: REQUEST_VALUE },
      body: JSON.stringify(layout),
    });
  } catch {
    // The engine has stopped; the widget stays where it was dropped until the page reloads.
  }
}

/** Keep a change made on this page, holding off the engine's older layouts until it is kept. */
async function keepChange(layout: OverlayLayout): Promise<void> {
  unsavedChangeCount += 1;
  await saveLayout(layout);
  unsavedChangeCount -= 1;
}

export function isEditingLayout(): boolean {
  return document.body.classList.contains(EDITING_CLASS);
}

function setEditing(isEditing: boolean): void {
  document.body.classList.toggle(EDITING_CLASS, isEditing);
  if (isEditing) {
    drawHudRegions();
  }
}

/** A part of League's own HUD, as shares of its window: left, top, right and bottom edges. */
interface HudRegion {
  readonly name: string;
  readonly left: number;
  readonly top: number;
  readonly right: number;
  readonly bottom: number;
}

// League's HUD at its default size, as shares of the window (layout slice L.3): a first guess,
// seen against a 1920 × 925 window, to be checked on the Mac. The minimap is worked out from the
// minimap layer, which sits on it.
const KILL_FEED_REGION: HudRegion = { name: "Kill feed", left: 0.84, top: 0.05, right: 1, bottom: 0.3 };
const FIXED_HUD_REGIONS: readonly HudRegion[] = [
  { name: "Score", left: 0.8, top: 0, right: 1, bottom: 0.045 },
  KILL_FEED_REGION,
  { name: "Champion bar", left: 0.3, top: 0.83, right: 0.7, bottom: 1 },
  { name: "Chat", left: 0, top: 0.64, right: 0.25, bottom: 0.83 },
  { name: "Ally portraits", left: 0, top: 0.2, right: 0.045, bottom: 0.55 },
];
// The minimap layer's side at League's scale 1, a share of the window's height (overlay.css).
const MINIMAP_HEIGHT_SHARE = 0.22;
// How many times a dropped widget is moved off a region; a move can land it on another.
const MOST_HUD_MOVES = 4;
// The gap left between a moved widget and the region it was moved off, in pixels.
const HUD_GAP_PIXELS = 4;
// How far below the kill feed the enemy strip's usual place is (overlay.css), in pixels.
const KILL_FEED_GAP_PIXELS = 8;

/** Return League's minimap as a region: where the minimap layer is, whether it shows or not. */
function minimapRegion(): HudRegion {
  const minimap = document.getElementById("minimap");
  const style = minimap === null ? null : getComputedStyle(minimap);
  const leagueScale = Number(style?.getPropertyValue("--minimap-scale") ?? "") || 1;
  const fitScale = Number(style?.getPropertyValue("--minimap-fit") ?? "") || 1;
  const heightShare = MINIMAP_HEIGHT_SHARE * leagueScale * fitScale;
  const widthShare = (heightShare * window.innerHeight) / window.innerWidth;
  const isLeft = minimap?.dataset["side"] === "left";
  const { x_share: nudgeRight, y_share: nudgeDown } = currentMinimapFit;
  return {
    name: "Minimap",
    left: (isLeft ? 0 : 1 - widthShare) + nudgeRight,
    top: 1 - heightShare + nudgeDown,
    right: (isLeft ? widthShare : 1) + nudgeRight,
    bottom: 1 + nudgeDown,
  };
}

/** Return League's HUD regions in this window: the fixed ones and the minimap. */
function hudRegions(): HudRegion[] {
  return [...FIXED_HUD_REGIONS, minimapRegion()];
}

/** Shade and name League's HUD regions, for edit mode: what a widget dropped there would cover. */
function drawHudRegions(): void {
  let layer = document.getElementById("hud-regions");
  if (layer === null) {
    layer = document.createElement("div");
    layer.id = "hud-regions";
    layer.setAttribute("aria-hidden", "true");
    document.body.prepend(layer);
  }
  layer.replaceChildren(
    ...hudRegions().map((region) => {
      const shade = document.createElement("div");
      shade.className = "hud-region";
      shade.textContent = region.name;
      shade.style.left = `${String(region.left * 100)}vw`;
      shade.style.top = `${String(region.top * 100)}vh`;
      shade.style.width = `${String((region.right - region.left) * 100)}vw`;
      shade.style.height = `${String((region.bottom - region.top) * 100)}vh`;
      return shade;
    }),
  );
}

/**
 * Return what a widget covers: its own box, or for the strips that span the window's width, the
 * box of what they hold, which is all that shows; null when nothing shows.
 */
function coveredBox(element: HTMLElement): DOMRect | null {
  if (element.id !== WIDGET_ELEMENT_IDS.objective_strip && element.id !== WIDGET_ELEMENT_IDS.callouts) {
    return element.getBoundingClientRect();
  }
  const boxes = [...element.children]
    .map((child) => child.getBoundingClientRect())
    .filter((box) => box.width > 0 && box.height > 0);
  if (boxes.length === 0) {
    return null;
  }
  const left = Math.min(...boxes.map((box) => box.left));
  const top = Math.min(...boxes.map((box) => box.top));
  const right = Math.max(...boxes.map((box) => box.right));
  const bottom = Math.max(...boxes.map((box) => box.bottom));
  return new DOMRect(left, top, right - left, bottom - top);
}

/**
 * Return how far, in pixels, to move a box so that it covers no HUD region and stays in the
 * window: the shortest way off each region it lands on, then back inside the window's edges.
 */
export function moveOffHud(box: DOMRect, regions: readonly HudRegion[], width: number, height: number): [number, number] {
  let right = 0;
  let down = 0;
  for (let move = 0; move < MOST_HUD_MOVES; move += 1) {
    const left = box.left + right;
    const top = box.top + down;
    const covered = regions.find(
      (region) =>
        left < region.right * width &&
        left + box.width > region.left * width &&
        top < region.bottom * height &&
        top + box.height > region.top * height,
    );
    if (covered === undefined) {
      break;
    }
    const ways: [number, number][] = [
      [covered.left * width - (left + box.width) - HUD_GAP_PIXELS, 0],
      [covered.right * width - left + HUD_GAP_PIXELS, 0],
      [0, covered.top * height - (top + box.height) - HUD_GAP_PIXELS],
      [0, covered.bottom * height - top + HUD_GAP_PIXELS],
    ];
    const inside = ways.filter(
      ([wayRight, wayDown]) =>
        left + wayRight >= 0 &&
        left + wayRight + box.width <= width &&
        top + wayDown >= 0 &&
        top + wayDown + box.height <= height,
    );
    const shortest = (inside.length > 0 ? inside : ways).reduce((best, way) =>
      Math.abs(way[0]) + Math.abs(way[1]) < Math.abs(best[0]) + Math.abs(best[1]) ? way : best,
    );
    right += shortest[0];
    down += shortest[1];
  }
  // Never outside the window, whatever the regions.
  const left = box.left + right;
  const top = box.top + down;
  right += Math.max(0, -left) - Math.max(0, left + box.width - width);
  down += Math.max(0, -top) - Math.max(0, top + box.height - height);
  return [right, down];
}

/** Move a dropped widget off League's HUD and into the window, and return its new place. */
function settleOffHud(widget: MovableWidget, element: HTMLElement, offset: WidgetOffset): WidgetOffset {
  const box = coveredBox(element);
  if (box === null) {
    return offset;
  }
  const [right, down] = moveOffHud(box, hudRegions(), window.innerWidth, window.innerHeight);
  if (right === 0 && down === 0) {
    return offset;
  }
  const settled = {
    x_share: shareOf(offset.x_share + right / window.innerWidth),
    y_share: shareOf(offset.y_share + down / window.innerHeight),
  };
  placeWidget(widget, settled);
  return settled;
}

/** How high and how low a widget may be shown, in pixels from the window's top. */
interface VerticalRoom {
  readonly highestTopPixels: number;
  readonly lowestBottomPixels: number;
}

/** Return what a widget would cover without the shift it is shown with now, or null when hidden. */
function unshiftedBox(widget: MovableWidget): DOMRect | null {
  const element = document.getElementById(WIDGET_ELEMENT_IDS[widget]);
  const box = element === null ? null : coveredBox(element);
  if (box === null || box.width === 0 || box.height === 0) {
    return null;
  }
  const [shownRight, shownDown] = windowShifts[widget] ?? NO_SHIFT;
  return new DOMRect(box.left - shownRight, box.top - shownDown, box.width, box.height);
}

/** Return how far right, in pixels, to show a box so that it is between the window's sides. */
function neededRightPixels(keptBox: DOMRect): number {
  return Math.max(0, -keptBox.left) - Math.max(0, keptBox.right - window.innerWidth);
}

/** Return whether a box, shown between the window's sides, stands over or under a region. */
function sharesAColumn(keptBox: DOMRect, region: HudRegion): boolean {
  const right = neededRightPixels(keptBox);
  return (
    keptBox.left + right < region.right * window.innerWidth &&
    keptBox.right + right > region.left * window.innerWidth
  );
}

/** Return where the enemy strip ends when it stands just above League's minimap. */
function bottomAboveMinimapPixels(): number {
  return minimapRegion().top * window.innerHeight - HUD_GAP_PIXELS;
}

/** Return where the enemy strip starts when it stands just below League's kill feed. */
function topBelowKillFeedPixels(): number {
  return KILL_FEED_REGION.bottom * window.innerHeight + KILL_FEED_GAP_PIXELS;
}

/**
 * Return how high and how low the enemy strip may be shown from its kept place. It never reaches
 * the minimap layer while that is on for the game, whether it has something to draw now or not,
 * for a limit that came and went with the first camp's timer would move the strip each time. It
 * is moved up as far as the kill feed's end, or the window's top edge where it stands beside the
 * kill feed; a strip the player keeps higher than that stays there.
 */
function enemyStripRoom(keptBox: DOMRect): VerticalRoom {
  const isMinimapLayerOn = document.getElementById("minimap")?.dataset["layer"] === "on";
  const isOverMinimap = isMinimapLayerOn && sharesAColumn(keptBox, minimapRegion());
  const isUnderKillFeed = sharesAColumn(keptBox, KILL_FEED_REGION);
  return {
    highestTopPixels: Math.max(0, Math.min(keptBox.top, isUnderKillFeed ? topBelowKillFeedPixels() : 0)),
    lowestBottomPixels: isOverMinimap ? bottomAboveMinimapPixels() : window.innerHeight,
  };
}

/**
 * Return how tall the enemy strip can be, in pixels, once it is moved up as far as it goes. While
 * it is dragged that is the room in its usual place, wherever it is: the strip keeps its lines on
 * the way, and is dropped at a height that has a place clear of League's HUD.
 */
export function enemyStripRoomPixels(): number {
  if (draggedWidget === "enemy_strip") {
    return bottomAboveMinimapPixels() - topBelowKillFeedPixels();
  }
  const keptBox = unshiftedBox("enemy_strip");
  if (keptBox === null) {
    return window.innerHeight;
  }
  const { highestTopPixels, lowestBottomPixels } = enemyStripRoom(keptBox);
  return lowestBottomPixels - highestTopPixels;
}

/**
 * Return how far right and down, in pixels, to show a widget from its kept place: as little as
 * brings it inside the window, and the enemy strip above the minimap layer.
 */
function neededShift(widget: MovableWidget, keptBox: DOMRect): WindowShift {
  const { highestTopPixels, lowestBottomPixels } =
    widget === "enemy_strip"
      ? enemyStripRoom(keptBox)
      : { highestTopPixels: 0, lowestBottomPixels: window.innerHeight };
  const up = Math.min(
    Math.max(0, keptBox.bottom - lowestBottomPixels),
    Math.max(0, keptBox.top - highestTopPixels),
  );
  // What is still outside the window comes in, whatever it then covers.
  const down = Math.max(0, up - keptBox.top) - Math.max(0, keptBox.bottom - up - window.innerHeight);
  return [Math.round(neededRightPixels(keptBox)), Math.round(down - up)];
}

/**
 * Show a widget inside the window when its place, or what it now holds, would put part of it
 * outside, and the enemy strip above the minimap layer: it is shifted by as little as brings it
 * there, and its kept place does not change.
 */
function keepInWindow(widget: MovableWidget): void {
  if (widget === draggedWidget) {
    return;
  }
  const [shownRight, shownDown] = windowShifts[widget] ?? NO_SHIFT;
  const keptBox = unshiftedBox(widget);
  const [neededRight, neededDown] = keptBox === null ? NO_SHIFT : neededShift(widget, keptBox);
  if (neededRight === shownRight && neededDown === shownDown) {
    return;
  }
  const { [widget]: _previousShift, ...otherShifts } = windowShifts;
  windowShifts =
    neededRight === 0 && neededDown === 0 ? otherShifts : { ...otherShifts, [widget]: [neededRight, neededDown] };
  placeWidget(widget, currentOffsets[widget] ?? USUAL_PLACE);
}

/**
 * Show every widget inside the window. Called as the widgets are drawn, for a widget grows and
 * shrinks with what it holds, and when the window changes size.
 */
export function keepWidgetsInWindow(): void {
  for (const widget of MOVABLE_WIDGETS) {
    keepInWindow(widget);
  }
}

/** Return what a widget covers once it is shown inside the window, or null when nothing shows. */
function boxInWindow(widget: MovableWidget): DOMRect | null {
  const keptBox = unshiftedBox(widget);
  if (keptBox === null || widget === draggedWidget) {
    return keptBox;
  }
  const [right, down] = neededShift(widget, keptBox);
  return new DOMRect(keptBox.left + right, keptBox.top + down, keptBox.width, keptBox.height);
}

/** Return whether two boxes reach into the same rows of the window, one beside the other. */
function shareRows(firstBox: DOMRect, secondBox: DOMRect): boolean {
  return firstBox.top < secondBox.bottom && firstBox.bottom > secondBox.top;
}

/**
 * Keep the callouts clear of the overview beside them: while they reach into its rows, they are no
 * wider than the room it leaves around their middle, and a longer one wraps. Callouts wholly above
 * or below it stay as wide as their text. The room is measured, for how wide both are depends on
 * the font the computer has. It is measured from the callouts' kept place and at their full width,
 * for where they are shown and how high they are depend on their width: a width worked out from
 * those changes with each drawing. Callouts that would wrap into a column higher than the window,
 * as large ones do in little room, stay as wide as their text: over the overview they can be read,
 * past the window's top they cannot. Called as the widgets are drawn.
 */
export function keepCalloutsBesideOverview(): void {
  const callouts = document.getElementById(WIDGET_ELEMENT_IDS.callouts);
  if (callouts === null) {
    return;
  }
  callouts.style.removeProperty("--callout-max-width");
  const keptCalloutsBox = unshiftedBox("callouts");
  const calloutsBox = boxInWindow("callouts");
  const overviewBox = boxInWindow("overview");
  if (
    keptCalloutsBox === null ||
    calloutsBox === null ||
    overviewBox === null ||
    !shareRows(calloutsBox, overviewBox)
  ) {
    return;
  }
  const middle = keptCalloutsBox.left + keptCalloutsBox.width / 2;
  const clearOfOverview = overviewBox.right + CALLOUT_GAP_PIXELS;
  // Near the window's right edge they are moved left to stay inside, and may take all there is.
  const room = Math.min(2 * (middle - clearOfOverview), window.innerWidth - clearOfOverview);
  if (room < NARROWEST_CALLOUT_PIXELS) {
    return;
  }
  // In the callouts' own points, which their size on the overlay then scales.
  const widest = Math.floor(room / (currentScales.callouts ?? USUAL_SCALE));
  callouts.style.setProperty("--callout-max-width", `${String(widest)}px`);
  const wrappedBox = unshiftedBox("callouts");
  if (wrappedBox !== null && wrappedBox.height > window.innerHeight) {
    callouts.style.removeProperty("--callout-max-width");
  }
}

/** Put every widget back; the minimap layer's fit and the opacity, which are no widget's place, stay. */
function resetLayout(): void {
  const usualLayout: OverlayLayout = {
    offsets: {},
    scales: {},
    minimap_fit: currentMinimapFit,
    opacity: currentOpacity,
    hidden: currentHidden,
  };
  showLayout(usualLayout);
  void keepChange(usualLayout);
}

/**
 * Turn a widget off or on (layout slice L.5): off, it never shows over the game; in edit mode it
 * stays in sight, faded, and the notice's button for it says "Show" instead of "Hide".
 */
function showOrHide(widget: MovableWidget, isHidden: boolean): void {
  const element = document.getElementById(WIDGET_ELEMENT_IDS[widget]);
  if (element !== null) {
    if (isHidden) {
      element.dataset["layoutHidden"] = "true";
    } else {
      delete element.dataset["layoutHidden"];
    }
  }
  const toggle = document.querySelector<HTMLButtonElement>(`.layout-editor [data-widget="${widget}"]`);
  if (toggle !== null) {
    toggle.textContent = `${isHidden ? "Show" : "Hide"} ${WIDGET_TITLES[widget]}`;
  }
}

/** Turn a widget off, or on again, and keep that. */
function toggleHidden(widget: MovableWidget): void {
  const isHidden = !currentHidden.includes(widget);
  currentHidden = isHidden
    ? [...currentHidden, widget]
    : currentHidden.filter((hiddenWidget) => hiddenWidget !== widget);
  showOrHide(widget, isHidden);
  void keepChange(currentLayout());
}

/** Return whether a point is on a widget's handle, its bottom right corner. */
function isOnHandle(element: HTMLElement, clientX: number, clientY: number): boolean {
  const bounds = element.getBoundingClientRect();
  return clientX >= bounds.right - HANDLE_PIXELS && clientY >= bounds.bottom - HANDLE_PIXELS;
}

/** Keep a widget's new size, without the one it had at its usual size. */
function withScale(widget: MovableWidget, scale: number): Partial<Record<MovableWidget, number>> {
  const { [widget]: _previous, ...otherScales } = currentScales;
  return scale === USUAL_SCALE ? otherScales : { ...otherScales, [widget]: scale };
}

/** Let a widget be dragged, and resized by its handle or the wheel, while editing. */
function makeMovable(widget: MovableWidget, element: HTMLElement): void {
  sizeWidget(widget, currentScales[widget] ?? USUAL_SCALE);
  element.addEventListener("pointerdown", (downEvent: PointerEvent) => {
    if (!isEditingLayout() || downEvent.button !== 0) {
      return;
    }
    downEvent.preventDefault();
    element.setPointerCapture(downEvent.pointerId);
    const isResizing = isOnHandle(element, downEvent.clientX, downEvent.clientY);
    // A widget shown inside the window, off its kept place, is dragged from where it shows.
    const keptOffset = currentOffsets[widget] ?? USUAL_PLACE;
    const [shiftRight, shiftDown] = windowShifts[widget] ?? NO_SHIFT;
    const startOffset: WidgetOffset =
      shiftRight === 0 && shiftDown === 0
        ? keptOffset
        : {
            x_share: shareOf(keptOffset.x_share + shiftRight / window.innerWidth),
            y_share: shareOf(keptOffset.y_share + shiftDown / window.innerHeight),
          };
    const { [widget]: _droppedShift, ...otherShifts } = windowShifts;
    windowShifts = otherShifts;
    const startScale = currentScales[widget] ?? USUAL_SCALE;
    let movedOffset = startOffset;
    let resizedScale = startScale;
    draggedWidget = widget;
    const move = (moveEvent: PointerEvent): void => {
      const right = moveEvent.clientX - downEvent.clientX;
      const down = moveEvent.clientY - downEvent.clientY;
      if (isResizing) {
        resizedScale = scaleOf(startScale + (right + down) * SCALE_PER_PIXEL);
        sizeWidget(widget, resizedScale);
        return;
      }
      movedOffset = {
        x_share: shareOf(startOffset.x_share + right / window.innerWidth),
        y_share: shareOf(startOffset.y_share + down / window.innerHeight),
      };
      placeWidget(widget, movedOffset);
    };
    const drop = (): void => {
      element.removeEventListener("pointermove", move);
      element.removeEventListener("pointerup", drop);
      element.removeEventListener("pointercancel", drop);
      draggedWidget = null;
      if (isResizing) {
        currentScales = withScale(widget, resizedScale);
      }
      // Dropped on League's HUD, or grown over it, the widget moves just off it (the owner:
      // "move them off automatically").
      const settledOffset = settleOffHud(widget, element, isResizing ? startOffset : movedOffset);
      const { [widget]: _previousOffset, ...otherOffsets } = currentOffsets;
      const isUsualPlace = settledOffset.x_share === 0 && settledOffset.y_share === 0;
      // A resize that leaves the widget in its usual place keeps no offset for it, as before.
      currentOffsets =
        isResizing && isUsualPlace ? otherOffsets : { ...otherOffsets, [widget]: settledOffset };
      void keepChange(currentLayout());
    };
    element.addEventListener("pointermove", move);
    element.addEventListener("pointerup", drop);
    element.addEventListener("pointercancel", drop);
  });
  element.addEventListener("wheel", (wheelEvent: WheelEvent) => {
    if (!isEditingLayout() || wheelEvent.deltaY === 0) {
      return;
    }
    wheelEvent.preventDefault();
    const step = wheelEvent.deltaY < 0 ? SCALE_PER_WHEEL_STEP : -SCALE_PER_WHEEL_STEP;
    const scale = scaleOf((currentScales[widget] ?? USUAL_SCALE) + step);
    currentScales = withScale(widget, scale);
    sizeWidget(widget, scale);
    // Unsaved from the wheel's first step until its size is kept, however many steps follow.
    if (wheelSaveTimer === undefined) {
      unsavedChangeCount += 1;
    } else {
      window.clearTimeout(wheelSaveTimer);
    }
    wheelSaveTimer = window.setTimeout(() => {
      wheelSaveTimer = undefined;
      void saveLayout(currentLayout()).then(() => {
        unsavedChangeCount -= 1;
      });
    }, WHEEL_SAVE_DELAY_MILLISECONDS);
  });
}

/** Make the widgets movable, add edit mode's notice, and let the macOS app turn edit mode on. */
export function startLayoutEditing(): void {
  for (const widget of MOVABLE_WIDGETS) {
    const element = document.getElementById(WIDGET_ELEMENT_IDS[widget]);
    if (element !== null) {
      makeMovable(widget, element);
    }
  }
  const notice = document.createElement("div");
  notice.className = "layout-editor";
  const noticeText = document.createElement("span");
  noticeText.textContent =
    "Drag a widget to move it; drag its corner or scroll over it to resize it. Press Esc when done; editing ends by itself after 2 minutes.";
  const resetButton = document.createElement("button");
  resetButton.type = "button";
  resetButton.textContent = "Reset layout";
  resetButton.addEventListener("click", resetLayout);
  const toggles = MOVABLE_WIDGETS.map((widget) => {
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.dataset["widget"] = widget;
    toggle.textContent = `Hide ${WIDGET_TITLES[widget]}`;
    toggle.addEventListener("click", () => {
      toggleHidden(widget);
    });
    return toggle;
  });
  notice.append(noticeText, resetButton, ...toggles);
  document.body.append(notice);
  window.addEventListener("resize", keepWidgetsInWindow);
  window.leagueasymodeSetEditing = setEditing;
  window.leagueasymodeResetLayout = resetLayout;
}
