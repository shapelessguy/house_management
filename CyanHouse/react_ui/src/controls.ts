// CC (Cyan Controls) catalogue — ported from the CyanControls app's `modeConfigs`.
// Each item is either a "room" command (POST /api/controls/room/{topic} with
// {command}) or a "function" command (POST /api/controls/fn/{command}). Sliders
// send { slide_value: 0..1 }.

export interface ControlItem {
  label: string;
  icon: string; // emoji
  topic: string; // room topic ("top" | "lights" | "tv" | "audio"); "" for fn commands
  command: string;
  room: boolean; // true -> /room/{topic}; false -> /fn/{command}
  row?: number;
  col?: number;
  colSpan?: number;
  slider?: boolean;
  tint?: string; // icon accent colour
  // Drawn instead of an emoji: a circle half one colour, half the other;
  // or a light strip, lit or not.
  split?: [string, string];
  strip?: "on" | "off";
  screens?: "on" | "off"; // two monitors, lit or dark
  // Opens a panel instead of sending a command: "voices", the bottom panel of CyanManager's voices.
  opens?: "voices";
  // One button for on and off: `command` turns it on, `off` turns it off, whichever the
  // state (`toggle`) says is next; it shows lit while on.
  toggle?: "strips" | "mousepad";
  off?: string;
}

// MOUSE has none either: it is the PC's touchpad (panels/MousePad.tsx); nor REMOTES,
// the virtual remotes (panels/Remotes.tsx).
export type ControlMode = "ALL" | "REMOTES" | "GROW" | "PC" | "MOUSE";
export const MODES: ControlMode[] = ["ALL", "REMOTES", "GROW", "PC", "MOUSE"];
export const MODE_ICON: Record<ControlMode, string> = {
  ALL: "▦",
  REMOTES: "📱",
  GROW: "🌱",
  PC: "💻",
  MOUSE: "🖱",
};

/** Separator lines are drawn above these rows in that mode's grid. */
export const SEPARATOR_BEFORE_ROW: Partial<Record<ControlMode, number[]>> = {
  GROW: [1, 2],
  PC: [1],
};

const CYAN = "#22b8cf";
export const RED = "#e5484d";
const GREEN = "#46a758";
const MAGENTA = "#e93d82";
const BLUE = "#4c9be8";
const PINK = "#ff9fc4";

export const MODE_CONFIGS: Record<Exclude<ControlMode, "ALL" | "REMOTES" | "MOUSE">, ControlItem[]> = {
  GROW: [
    { label: "UV ON", icon: "🟣", topic: "lights", command: "on", room: true, row: 0, col: 0, tint: MAGENTA },
    { label: "UV OFF", icon: "⚫", topic: "lights", command: "off", room: true, row: 0, col: 1 },
    // Half ON (purple), half OFF (black), like those two.
    { label: "UV AUTO", icon: "", split: ["#ab47bc", "#424242"], topic: "lights", command: "auto", room: true, row: 0, col: 2, tint: MAGENTA },
    { label: "Strips", icon: "", strip: "on", topic: "strips", command: "on", off: "off", toggle: "strips", room: true, row: 1, col: 0, tint: GREEN },
    { label: "Top lights", icon: "💡", topic: "top", command: "w", room: true, row: 1, col: 1, tint: RED },
    { label: "Mousepad", icon: "🖱", topic: "", command: "TURN_ON_MOUSEPAD", off: "TURN_OFF_MOUSEPAD", toggle: "mousepad", room: false, row: 1, col: 2, tint: GREEN },
    { label: "Voices", icon: "🗣", topic: "", command: "", opens: "voices", room: false, row: 2, col: 1, tint: PINK },
  ],
  PC: [
    { label: "Screens ON", icon: "", screens: "on", topic: "", command: "TURN_ON_MONITORS", room: false, row: 0, col: 0, tint: GREEN },
    { label: "TV ON/OFF", icon: "📺", topic: "tv", command: "power", room: true, row: 0, col: 1, tint: RED },
    { label: "Screens OFF", icon: "", screens: "off", topic: "", command: "SHUTDOWN_MONITORS", room: false, row: 0, col: 2, tint: RED },
    // row 1, col 1: the PC's sound on this device (ControlsPanel's ctl-audio-cell)
    { label: "PHONES", icon: "🎧", topic: "", command: "HEADPHONES", room: false, row: 1, col: 0, tint: BLUE },
    { label: "Speaker", icon: "🔊", topic: "", command: "SPEAKERS", room: false, row: 1, col: 2, tint: CYAN },
    { label: "Prev", icon: "⏮", topic: "", command: "PREV", room: false, row: 2, col: 0 },
    { label: "PLAY", icon: "⏯", topic: "", command: "PLAY_PAUSE", room: false, row: 2, col: 1, tint: GREEN },
    { label: "Next", icon: "⏭", topic: "", command: "NEXT", room: false, row: 2, col: 2 },
    { label: "AUDIO PWR", icon: "⚡", topic: "audio", command: "on/off", room: true, row: 3, col: 1, tint: RED },
  ],
};

/** The OS volume slider -- not in any mode's grid: its card sits above the
 *  mode tabs, always on screen (see ControlsPanel). */
export const VOLUME_ITEM: ControlItem = {
  label: "OS Volume", icon: "🔊", topic: "", command: "SET_VOLUME", room: false, slider: true,
};

/** ALL mode: de-duplicated union (by label) of every mode, flowed responsively. */
export function allItems(): ControlItem[] {
  const seen = new Set<string>();
  const out: ControlItem[] = [];
  for (const list of Object.values(MODE_CONFIGS))
    for (const it of list)
      if (!seen.has(it.label)) {
        seen.add(it.label);
        out.push({ ...it, row: undefined, col: undefined, colSpan: undefined });
      }
  return out;
}
