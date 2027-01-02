/**
 * The settings page: what the overlay shows, where, and the friends list. Each change of what
 * shows is saved at once and reaches the overlay with its next state; the engine keeps it in
 * `preferences.json` for the next run. The layout's sliders place and size each widget, and fit
 * the minimap layer, moving the overlay as they slide; the engine keeps them in `layout.json`,
 * as it does a drag in edit mode (layout slice L.2). The friends' Riot IDs are saved with their own button and
 * kept in `friends.json`; the overlay and the post-game case mark those players (phase 11.5).
 */

import { USUAL_MINIMAP_FIT, WIDGET_TITLES } from "./layout.js";
import {
  MAX_MINIMAP_FIT_SCALE,
  MAX_MINIMAP_NUDGE_SHARE,
  MAX_WIDGET_SCALE,
  MIN_MINIMAP_FIT_SCALE,
  MIN_OVERLAY_OPACITY,
  MIN_WIDGET_SCALE,
  MOVABLE_WIDGETS,
  type MinimapFit,
  type MovableWidget,
  type OverlayLayout,
  type OverlayPreferences,
  PREFERENCE_NAMES,
  type WidgetOffset,
  isOverlayLayout,
  isOverlayPreferences,
} from "./state.js";

// The header the server asks of a change, which a page elsewhere cannot send.
const REQUEST_HEADER = "X-LeagueasyMode-Request";
const REQUEST_VALUE = "preferences";
const FRIENDS_REQUEST_VALUE = "friends";
const CLAUDE_TAKE_REQUEST_VALUE = "claude-take";
const LAYOUT_REQUEST_VALUE = "layout";
// A slider's moves are sent once it rests this long, so the overlay follows without a request a step.
const LAYOUT_SAVE_DELAY_MILLISECONDS = 100;
const PERCENT = 100;
// Shares are kept to four decimals, as a drag in edit mode keeps them.
const SHARE_PRECISION = 10_000;

/** Claude's take's settings (phase 11.8), and whether the `claude` command was found. */
interface ClaudeTakeAnswer {
  readonly settings: { readonly enabled: boolean; readonly style: string; readonly model: string };
  readonly is_available: boolean;
}

function isClaudeTakeAnswer(value: unknown): value is ClaudeTakeAnswer {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const record = value as Record<string, unknown>;
  const settings = record["settings"];
  if (typeof settings !== "object" || settings === null) {
    return false;
  }
  const settingsRecord = settings as Record<string, unknown>;
  return (
    typeof record["is_available"] === "boolean" &&
    typeof settingsRecord["enabled"] === "boolean" &&
    typeof settingsRecord["style"] === "string" &&
    typeof settingsRecord["model"] === "string"
  );
}

type PreferenceName = (typeof PREFERENCE_NAMES)[number];

const DESCRIPTIONS: Readonly<Record<PreferenceName, readonly [string, string]>> = {
  show_you_panel: [
    "You panel",
    "Whether their damage is mostly physical or magic, how long you have held your gold and, before 10:00, your lane opponent’s usual numbers.",
  ],
  show_enemy_estimates: [
    "Enemy estimates",
    "Each player’s gold, an enemy’s next item and next big level, and where their jungler just was.",
  ],
  show_callouts: [
    "Callouts",
    "Short notices: a spell you marked is back, and on the Rift where their jungler usually starts and goes. In ARAM and the other modes, an inhibitor open too.",
  ],
  show_moments: [
    "Moments about friends",
    "A line for chat when a friend's game hands over ammo, such as a second death to their lane opponent. Never on screen; ⌃⌥C copies the newest.",
  ],
  show_team_calls: [
    "Team calls",
    "Calm calls for the whole team, such as staying alive and warding before a dragon, to paste in team chat. Never on screen; ⌃⌥C copies the newest.",
  ],
  speak_callouts: [
    "Speak callouts",
    "Each new callout read aloud in macOS’s voice, with a few that are not on screen: an objective soon, a numbers advantage once the fight is over and, on the Rift, an inhibitor open. Off unless turned on.",
  ],
  click_to_mark: [
    "Click to mark spells",
    "Buttons on each enemy’s row that start their Flash, other summoner spell or ultimate timer in one click, beside the ⌃⌥ shortcuts. The overlay takes the clicks on those buttons only. Off unless turned on.",
  ],
  detailed_enemy_rows: [
    "Detailed enemy rows",
    "Every line on each enemy’s row that there is room for above League’s minimap: rank and record all game, health, armor and magic resist, unspent gold and next item. In ARAM and its Mayhem, health, armor and magic resist, and next item. Off: only what may change a decision now.",
  ],
  details_on_hold: [
    "Details only while Tab or ⌥ is held",
    "At a glance, only what matters now: a monster around its spawn, who is alive, what stands open, and the spells you marked. Holding Tab or ⌥ Option shows the rest: gold, the You panel, every enemy’s row and the spell buttons. Off: always shown.",
  ],
  show_ultimate_count: [
    "Count the ultimates learned",
    "Beside each team’s name in the overview you hold Tab or ⌥ for, how many of its players have learned their ultimate, going by their level: 6 for most champions. Not how many are ready: the game does not show anyone’s cooldowns. Off unless turned on.",
  ],
  show_experimental_estimates: [
    "Show experimental estimates",
    "Guesses that have yet to do better than chance on 20 or more recorded games: the win chance, a fight’s chance, objective contests and the minimap layer, each with its own switch once this is on; and the camps down, the enemy’s wards, where each enemy likely is, their jungler’s path, trips to base and a laner gone missing.",
  ],
  show_win_chance: ["Win chance", "Your team's chance to win, and what moves it most, at the top of the enemy strip."],
  show_fight_chance: ["Fight chance", "The chance your team wins a fight between everyone alive now."],
  show_contests: ["Objective contests", "How long your team takes on a monster that is up, and whether the enemy can come."],
  show_minimap: ["Minimap layer", "Where each enemy likely is, the camps down and their control wards, over League's minimap."],
  minimap_roamers_only: [
    "Minimap: jungler and roamers only",
    "Marks only the enemy jungler, and laners likely away from their lane, on the minimap layer; a laner holding their wave is left off. Off unless turned on.",
  ],
};
// The switches of what shows only with the experimental estimates on. Without them each would draw
// nothing, so they are left out until then; what each was set to is kept. On the Rift the enemy
// strip stays above League's minimap as before, unless the minimap layer was turned off.
const EXPERIMENTAL_NAMES: ReadonlySet<PreferenceName> = new Set<PreferenceName>([
  "show_win_chance",
  "show_fight_chance",
  "show_contests",
  "show_minimap",
  "minimap_roamers_only",
]);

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

/** Return the preferences the form shows now. */
function chosenPreferences(form: HTMLFormElement): OverlayPreferences {
  const chosen: Record<string, boolean> = {};
  for (const name of PREFERENCE_NAMES) {
    const input = form.elements.namedItem(name);
    chosen[name] = input instanceof HTMLInputElement && input.checked;
  }
  return chosen as unknown as OverlayPreferences;
}

async function save(form: HTMLFormElement, status: HTMLElement): Promise<void> {
  status.textContent = "Saving…";
  status.dataset["state"] = "saving";
  try {
    const response = await fetch("/preferences", {
      method: "PUT",
      headers: { "Content-Type": "application/json", [REQUEST_HEADER]: REQUEST_VALUE },
      body: JSON.stringify(chosenPreferences(form)),
    });
    status.textContent = response.ok ? "Saved" : `Not saved: the engine answered ${String(response.status)}`;
    status.dataset["state"] = response.ok ? "saved" : "failed";
  } catch {
    status.textContent = "Not saved: the engine is not running";
    status.dataset["state"] = "failed";
  }
}

/** Return the Riot IDs typed in the friends box, one a line, blank lines left out. */
export function riotIdsOf(text: string): string[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "");
}

function isFriendsList(value: unknown): value is { readonly riot_ids: readonly string[] } {
  return (
    typeof value === "object" &&
    value !== null &&
    Array.isArray((value as Record<string, unknown>)["riot_ids"]) &&
    ((value as Record<string, unknown>)["riot_ids"] as unknown[]).every((item) => typeof item === "string")
  );
}

async function saveFriends(box: HTMLTextAreaElement, status: HTMLElement): Promise<void> {
  status.textContent = "Saving…";
  status.dataset["state"] = "saving";
  try {
    const response = await fetch("/friends", {
      method: "PUT",
      headers: { "Content-Type": "application/json", [REQUEST_HEADER]: FRIENDS_REQUEST_VALUE },
      body: JSON.stringify({ riot_ids: riotIdsOf(box.value) }),
    });
    const answer: unknown = await response.json();
    if (response.ok && isFriendsList(answer)) {
      box.value = answer.riot_ids.join("\n");
      status.textContent = `Saved: ${String(answer.riot_ids.length)} friends`;
      status.dataset["state"] = "saved";
      return;
    }
    const message =
      typeof answer === "object" && answer !== null && typeof (answer as Record<string, unknown>)["message"] === "string"
        ? String((answer as Record<string, unknown>)["message"])
        : `the engine answered ${String(response.status)}`;
    status.textContent = `Not saved: ${message}`;
    status.dataset["state"] = "failed";
  } catch {
    status.textContent = "Not saved: the engine is not running";
    status.dataset["state"] = "failed";
  }
}

/** Draw the friends list: a box of Riot IDs, one a line, and its button. */
function friendsElement(riotIds: readonly string[]): HTMLElement {
  const section = htmlElement("section", "settings-friends");
  const heading = htmlElement("h2", "", "Friends");
  heading.id = "friends-title";
  const description = htmlElement(
    "p",
    "settings-description",
    "Their Riot IDs, one a line, as name#tag. The overlay marks them in a game and in the post-game case. Kept on this Mac only.",
  );
  description.id = "friends-description";
  const box = htmlElement("textarea", "settings-friends-box");
  box.name = "friends";
  box.rows = 6;
  box.placeholder = "Name#TAG";
  box.spellcheck = false;
  box.value = riotIds.join("\n");
  box.setAttribute("aria-labelledby", heading.id);
  box.setAttribute("aria-describedby", description.id);
  const button = htmlElement("button", "settings-friends-save", "Save friends");
  button.type = "button";
  const status = htmlElement("p", "settings-friends-status");
  status.setAttribute("role", "status");
  button.addEventListener("click", () => {
    void saveFriends(box, status);
  });
  section.append(heading, description, box, button, status);
  return section;
}

function claudeTakeAvailabilityText(isAvailable: boolean): string {
  return isAvailable
    ? "The claude command was found on this Mac."
    : "The claude command was not found on this Mac: install Claude Code and sign in, or set LEAGUEASYMODE_CLAUDE_COMMAND.";
}

async function saveClaudeTake(
  enabled: HTMLInputElement,
  style: HTMLInputElement,
  model: HTMLInputElement,
  status: HTMLElement,
): Promise<void> {
  status.textContent = "Saving…";
  status.dataset["state"] = "saving";
  try {
    const response = await fetch("/claude-take", {
      method: "PUT",
      headers: { "Content-Type": "application/json", [REQUEST_HEADER]: CLAUDE_TAKE_REQUEST_VALUE },
      body: JSON.stringify({ enabled: enabled.checked, style: style.value.trim(), model: model.value.trim() }),
    });
    const answer: unknown = await response.json();
    if (response.ok && isClaudeTakeAnswer(answer)) {
      status.textContent = `Saved. ${claudeTakeAvailabilityText(answer.is_available)}`;
      status.dataset["state"] = "saved";
      return;
    }
    status.textContent = `Not saved: the engine answered ${String(response.status)}`;
    status.dataset["state"] = "failed";
  } catch {
    status.textContent = "Not saved: the engine is not running";
    status.dataset["state"] = "failed";
  }
}

function claudeFieldElement(labelText: string, input: HTMLInputElement): HTMLElement {
  const label = htmlElement("label", "settings-claude-field");
  label.append(htmlElement("span", "", labelText), input);
  return label;
}

/** Draw Claude's take's settings: on or off, the style, the model, and its button. */
function claudeTakeElement(answer: ClaudeTakeAnswer): HTMLElement {
  const section = htmlElement("section", "settings-claude");
  const description = htmlElement(
    "p",
    "settings-description",
    "Rewords the lines ⌃⌥C copies with the claude command on this Mac and your own Claude login, in your style. Only the wording and the style are sent: numbers and champions are filled back in here, and every line is checked again. Each line uses your Claude plan. Off unless turned on.",
  );
  const enabled = htmlElement("input", "");
  enabled.type = "checkbox";
  enabled.name = "claude_take_enabled";
  enabled.checked = answer.settings.enabled;
  const enabledLabel = htmlElement("label", "settings-claude-field settings-claude-switch");
  enabledLabel.append(enabled, document.createTextNode(" Reword with Claude"));
  const style = htmlElement("input", "");
  style.type = "text";
  style.name = "claude_take_style";
  style.maxLength = 200;
  style.placeholder = "pirate, sports commentator, …";
  style.value = answer.settings.style;
  const model = htmlElement("input", "");
  model.type = "text";
  model.name = "claude_take_model";
  model.maxLength = 80;
  model.placeholder = "the claude command's default";
  model.value = answer.settings.model;
  const button = htmlElement("button", "settings-friends-save", "Save Claude's take");
  button.type = "button";
  const status = htmlElement("p", "settings-claude-status", claudeTakeAvailabilityText(answer.is_available));
  status.setAttribute("role", "status");
  button.addEventListener("click", () => {
    void saveClaudeTake(enabled, style, model, status);
  });
  section.append(
    htmlElement("h2", "", "Claude's take"),
    description,
    enabledLabel,
    claudeFieldElement("Style", style),
    claudeFieldElement("Model", model),
    button,
    status,
  );
  return section;
}

function shareOfPercent(percent: number): number {
  return Math.round((percent / PERCENT) * SHARE_PRECISION) / SHARE_PRECISION;
}

function percentText(percent: number): string {
  return `${String(percent)}%`;
}

/** One slider, its visible label, and an output that says its value. */
interface Slider {
  readonly row: HTMLElement;
  readonly input: HTMLInputElement;
  readonly setValue: (percent: number) => void;
}

function sliderElement(
  id: string,
  visibleLabel: string,
  accessibleName: string,
  range: { readonly min: number; readonly max: number; readonly step: number },
  onSlide: (percent: number) => void,
): Slider {
  const row = htmlElement("div", "settings-slider");
  const label = htmlElement("label", "", visibleLabel);
  label.htmlFor = id;
  const input = htmlElement("input", "");
  input.type = "range";
  input.id = id;
  input.min = String(range.min);
  input.max = String(range.max);
  input.step = String(range.step);
  input.setAttribute("aria-label", accessibleName);
  const output = htmlElement("output", "");
  output.htmlFor.add(id);
  const setValue = (percent: number): void => {
    input.value = String(percent);
    output.textContent = percentText(percent);
  };
  input.addEventListener("input", () => {
    const percent = Number(input.value);
    output.textContent = percentText(percent);
    onSlide(percent);
  });
  row.append(label, input, output);
  return { row, input, setValue };
}

/** Draw the layout's sliders: each widget's place and size, and the minimap layer's fit. */
function layoutElement(startLayout: OverlayLayout): HTMLElement {
  let layout = startLayout;
  let saveTimer: number | undefined;
  const section = htmlElement("section", "settings-layout");
  const status = htmlElement("p", "settings-layout-status");
  status.setAttribute("role", "status");
  const refreshers: (() => void)[] = [];
  /** Show the layout the engine keeps, on every slider. */
  const showKeptLayout = (keptLayout: OverlayLayout): void => {
    layout = keptLayout;
    for (const refresh of refreshers) {
      refresh();
    }
  };
  const saveLayout = async (): Promise<void> => {
    const sentLayout = layout;
    try {
      const response = await fetch("/layout", {
        method: "PUT",
        headers: { "Content-Type": "application/json", [REQUEST_HEADER]: LAYOUT_REQUEST_VALUE },
        body: JSON.stringify(sentLayout),
      });
      const answer: unknown = response.ok ? await response.json() : null;
      // The engine pulls a place far outside the window back: the slider goes where the widget
      // is, unless it was moved again since.
      if (isOverlayLayout(answer) && layout === sentLayout) {
        showKeptLayout(answer);
      }
      status.textContent = response.ok ? "Saved" : `Not saved: the engine answered ${String(response.status)}`;
      status.dataset["state"] = response.ok ? "saved" : "failed";
    } catch {
      status.textContent = "Not saved: the engine is not running";
      status.dataset["state"] = "failed";
    }
  };
  const change = (changed: OverlayLayout): void => {
    layout = changed;
    window.clearTimeout(saveTimer);
    saveTimer = window.setTimeout(() => {
      saveTimer = undefined;
      void saveLayout();
    }, LAYOUT_SAVE_DELAY_MILLISECONDS);
  };
  const setOffset = (widget: MovableWidget, offset: WidgetOffset): void => {
    const { [widget]: _previous, ...otherOffsets } = layout.offsets;
    const isUsualPlace = offset.x_share === 0 && offset.y_share === 0;
    change({ ...layout, offsets: isUsualPlace ? otherOffsets : { ...otherOffsets, [widget]: offset } });
  };
  const setScale = (widget: MovableWidget, scale: number): void => {
    const { [widget]: _previous, ...otherScales } = layout.scales;
    change({ ...layout, scales: scale === 1 ? otherScales : { ...otherScales, [widget]: scale } });
  };
  const setFit = (fit: MinimapFit): void => {
    change({ ...layout, minimap_fit: fit });
  };
  const widgetGroups = MOVABLE_WIDGETS.map((widget) => {
    const title = WIDGET_TITLES[widget];
    const placeRange = { min: -PERCENT, max: PERCENT, step: 0.5 };
    const offsetOf = (): WidgetOffset => layout.offsets[widget] ?? { x_share: 0, y_share: 0 };
    const across = sliderElement(`${widget}-x`, "X", `${title} X`, placeRange, (percent) => {
      setOffset(widget, { ...offsetOf(), x_share: shareOfPercent(percent) });
    });
    const down = sliderElement(`${widget}-y`, "Y", `${title} Y`, placeRange, (percent) => {
      setOffset(widget, { ...offsetOf(), y_share: shareOfPercent(percent) });
    });
    const sizeRange = { min: MIN_WIDGET_SCALE * PERCENT, max: MAX_WIDGET_SCALE * PERCENT, step: 1 };
    const size = sliderElement(`${widget}-size`, "Size", `${title} size`, sizeRange, (percent) => {
      setScale(widget, percent / PERCENT);
    });
    const refresh = (): void => {
      across.setValue(Math.round(offsetOf().x_share * PERCENT * 2) / 2);
      down.setValue(Math.round(offsetOf().y_share * PERCENT * 2) / 2);
      size.setValue(Math.round((layout.scales[widget] ?? 1) * PERCENT));
    };
    refreshers.push(refresh);
    const reset = htmlElement("button", "settings-layout-reset", "Reset");
    reset.type = "button";
    reset.setAttribute("aria-label", `Reset ${title}`);
    reset.addEventListener("click", () => {
      const { [widget]: _offset, ...otherOffsets } = layout.offsets;
      const { [widget]: _scale, ...otherScales } = layout.scales;
      change({ ...layout, offsets: otherOffsets, scales: otherScales });
      refresh();
    });
    // Off, the widget never shows over the game; edit mode's notice turns it on and off too.
    const shown = htmlElement("input", "");
    shown.type = "checkbox";
    shown.setAttribute("aria-label", `${title} shown`);
    const shownLabel = htmlElement("label", "settings-layout-shown");
    shownLabel.append(shown, document.createTextNode(" Shown"));
    shown.addEventListener("change", () => {
      const otherHidden = layout.hidden.filter((hiddenWidget) => hiddenWidget !== widget);
      change({ ...layout, hidden: shown.checked ? otherHidden : [...otherHidden, widget] });
    });
    refreshers.push(() => {
      shown.checked = !layout.hidden.includes(widget);
    });
    const group = htmlElement("fieldset", "settings-layout-widget");
    group.append(htmlElement("legend", "", title), shownLabel, across.row, down.row, size.row, reset);
    return group;
  });
  const fitScaleRange = { min: MIN_MINIMAP_FIT_SCALE * PERCENT, max: MAX_MINIMAP_FIT_SCALE * PERCENT, step: 1 };
  const nudgeRange = { min: -MAX_MINIMAP_NUDGE_SHARE * PERCENT, max: MAX_MINIMAP_NUDGE_SHARE * PERCENT, step: 0.1 };
  const fitSize = sliderElement("minimap-size", "Size", "Minimap size", fitScaleRange, (percent) => {
    setFit({ ...layout.minimap_fit, scale: percent / PERCENT });
  });
  const fitAcross = sliderElement("minimap-x", "X", "Minimap X", nudgeRange, (percent) => {
    setFit({ ...layout.minimap_fit, x_share: shareOfPercent(percent) });
  });
  const fitDown = sliderElement("minimap-y", "Y", "Minimap Y", nudgeRange, (percent) => {
    setFit({ ...layout.minimap_fit, y_share: shareOfPercent(percent) });
  });
  const refreshFit = (): void => {
    fitSize.setValue(Math.round(layout.minimap_fit.scale * PERCENT));
    fitAcross.setValue(Math.round(layout.minimap_fit.x_share * PERCENT * 10) / 10);
    fitDown.setValue(Math.round(layout.minimap_fit.y_share * PERCENT * 10) / 10);
  };
  refreshers.push(refreshFit);
  const fitReset = htmlElement("button", "settings-layout-reset", "Reset");
  fitReset.type = "button";
  fitReset.setAttribute("aria-label", "Reset minimap fit");
  fitReset.addEventListener("click", () => {
    setFit(USUAL_MINIMAP_FIT);
    refreshFit();
  });
  const fitGroup = htmlElement("fieldset", "settings-layout-widget");
  fitGroup.append(
    htmlElement("legend", "", "Minimap layer"),
    htmlElement("p", "settings-description", "Fits the layer over League's minimap where the two do not line up."),
    fitSize.row,
    fitAcross.row,
    fitDown.row,
    fitReset,
  );
  const opacityRange = { min: MIN_OVERLAY_OPACITY * PERCENT, max: PERCENT, step: 5 };
  const opacity = sliderElement("overlay-opacity", "Opacity", "Background opacity", opacityRange, (percent) => {
    change({ ...layout, opacity: percent / PERCENT });
  });
  refreshers.push(() => {
    opacity.setValue(Math.round(layout.opacity * PERCENT));
  });
  const opacityGroup = htmlElement("fieldset", "settings-layout-widget");
  opacityGroup.append(
    htmlElement("legend", "", "See-through"),
    htmlElement(
      "p",
      "settings-description",
      "How much of the widgets' backgrounds shows, so the game shows through them; their text stays as it is.",
    ),
    opacity.row,
  );
  for (const refresh of refreshers) {
    refresh();
  }
  // Back on this page after a drag in edit mode: show where the widgets are now.
  window.addEventListener("focus", () => {
    void (async () => {
      try {
        const response = await fetch("/layout");
        const answer: unknown = response.ok ? await response.json() : null;
        if (isOverlayLayout(answer) && saveTimer === undefined) {
          showKeptLayout(answer);
        }
      } catch {
        // The engine has stopped; the sliders stay as they are.
      }
    })();
  });
  section.append(
    htmlElement("h2", "", "Layout"),
    htmlElement(
      "p",
      "settings-description",
      "Where each widget sits, as a share of League's window from its usual place, and its size. The overlay moves as you slide; dragging in Edit layout does the same.",
    ),
    opacityGroup,
    ...widgetGroups,
    fitGroup,
    status,
  );
  return section;
}

/** Draw the form, one switch for each preference, the layout, the friends list and Claude's take. */
export function renderSettings(
  root: HTMLElement,
  preferences: OverlayPreferences,
  friendRiotIds: readonly string[] = [],
  claudeTake: ClaudeTakeAnswer | null = null,
  layout: OverlayLayout | null = null,
): void {
  const form = htmlElement("form", "settings-form");
  const status = htmlElement("p", "settings-status");
  status.setAttribute("role", "status");
  const experimentalRows: HTMLElement[] = [];
  const showExperimentalRows = (isOn: boolean): void => {
    for (const row of experimentalRows) {
      row.hidden = !isOn;
    }
  };
  for (const name of PREFERENCE_NAMES) {
    const [title, description] = DESCRIPTIONS[name];
    const label = htmlElement("label", "settings-row");
    const input = htmlElement("input", "");
    input.type = "checkbox";
    input.name = name;
    input.checked = preferences[name];
    input.addEventListener("change", () => {
      if (name === "show_experimental_estimates") {
        showExperimentalRows(input.checked);
      }
      void save(form, status);
    });
    // The switch is named by its title alone; its description is read after it.
    const titleElement = htmlElement("strong", "", title);
    titleElement.id = `${name}-title`;
    const descriptionElement = htmlElement("span", "settings-description", description);
    descriptionElement.id = `${name}-description`;
    input.setAttribute("aria-labelledby", titleElement.id);
    input.setAttribute("aria-describedby", descriptionElement.id);
    const text = htmlElement("span", "settings-text");
    text.append(titleElement, descriptionElement);
    label.append(input, text);
    form.append(label);
    if (EXPERIMENTAL_NAMES.has(name)) {
      experimentalRows.push(label);
    }
  }
  showExperimentalRows(preferences.show_experimental_estimates);
  root.replaceChildren(
    htmlElement("h1", "summary-result", "What the overlay shows"),
    htmlElement("p", "summary-detail", "Each change shows at once, and is kept for the next game."),
    form,
    status,
    ...(layout === null ? [] : [layoutElement(layout)]),
    friendsElement(friendRiotIds),
    ...(claudeTake === null ? [] : [claudeTakeElement(claudeTake)]),
  );
}

async function start(): Promise<void> {
  const root = document.getElementById("settings");
  if (root === null) {
    return;
  }
  try {
    const [response, friendsResponse, claudeResponse, layoutResponse] = await Promise.all([
      fetch("/preferences"),
      fetch("/friends"),
      fetch("/claude-take"),
      fetch("/layout"),
    ]);
    const preferences: unknown = response.ok ? await response.json() : null;
    const layout: unknown = layoutResponse.ok ? await layoutResponse.json() : null;
    const friends: unknown = friendsResponse.ok ? await friendsResponse.json() : null;
    const claudeTake: unknown = claudeResponse.ok ? await claudeResponse.json() : null;
    if (isOverlayPreferences(preferences)) {
      renderSettings(
        root,
        preferences,
        isFriendsList(friends) ? friends.riot_ids : [],
        isClaudeTakeAnswer(claudeTake) ? claudeTake : null,
        isOverlayLayout(layout) ? layout : null,
      );
      return;
    }
  } catch {
    // Shown below: the engine is not running.
  }
  root.replaceChildren(
    htmlElement("h1", "summary-result", "Settings"),
    htmlElement("p", "summary-detail", "The engine is not running; start LeagueasyMode and open this page again."),
  );
}

void start();
