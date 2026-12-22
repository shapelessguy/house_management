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
  slider?: boolean;
  tint?: string; // icon accent colour
  // Drawn instead of an emoji: a circle half one colour, half the other;
  // or a light strip, lit or not.
  split?: [string, string];
  strip?: "on" | "off";
  screens?: "on" | "off"; // two monitors, lit or dark
  glyph?: "speakerPower"; // one of icons.tsx's, instead of the emoji
  // Opens a panel instead of sending a command: "voices", the bottom panel of CyanManager's voices.
  opens?: "voices";
  // One button for on and off: `command` turns it on, `off` turns it off, whichever the
  // state (`toggle`) says is next; it shows lit while on.
  toggle?: "strips" | "mousepad" | "tvdim";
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

const CYAN = "#22b8cf";
export const RED = "#e5484d";
const GREEN = "#46a758";
const MAGENTA = "#e93d82";
const BLUE = "#4c9be8";
const PINK = "#ff9fc4";

/** GROW's and PC's buttons. Where each goes (a round key, the dial, a rocker) is
 *  ControlsPanel's GROW / PC layout, by label. */
export const MODE_CONFIGS: Record<Exclude<ControlMode, "ALL" | "REMOTES" | "MOUSE">, ControlItem[]> = {
  GROW: [
    { label: "UV ON", icon: "🟣", topic: "lights", command: "on", room: true, tint: MAGENTA },
    // Half ON (purple), half OFF (black), like those two: between them.
    { label: "UV AUTO", icon: "", split: ["#ab47bc", "#424242"], topic: "lights", command: "auto", room: true, tint: MAGENTA },
    { label: "UV OFF", icon: "⚫", topic: "lights", command: "off", room: true },
    { label: "Strips", icon: "", strip: "on", topic: "strips", command: "on", off: "off", toggle: "strips", room: true, tint: GREEN },
    { label: "Top lights", icon: "💡", topic: "top", command: "w", room: true, tint: RED },
    { label: "Mousepad", icon: "🖱", topic: "", command: "TURN_ON_MOUSEPAD", off: "TURN_OFF_MOUSEPAD", toggle: "mousepad", room: false, tint: GREEN },
    { label: "Voices", icon: "🗣", topic: "", command: "", opens: "voices", room: false, tint: PINK },
  ],
  PC: [
    { label: "Screens ON", icon: "", screens: "on", topic: "", command: "TURN_ON_MONITORS", room: false, tint: GREEN },
    { label: "TV ON/OFF", icon: "📺", topic: "tv", command: "power", room: true, tint: RED },
    // The TV's picture mode: Filmmaker (dim, lit) or Standard; CyanManager walks the TV's menu.
    { label: "TV DIM", icon: "🌙", topic: "", command: "TV_PICTURE_FILMMAKER", off: "TV_PICTURE_STANDARD", toggle: "tvdim", room: false, tint: BLUE },
    { label: "Screens OFF", icon: "", screens: "off", topic: "", command: "SHUTDOWN_MONITORS", room: false, tint: RED },
    { label: "PHONES", icon: "🎧", topic: "", command: "HEADPHONES", room: false, tint: BLUE },
    { label: "Speaker", icon: "🔊", topic: "", command: "SPEAKERS", room: false, tint: CYAN },
    { label: "Prev", icon: "⏮", topic: "", command: "PREV", room: false },
    { label: "PLAY", icon: "⏯", topic: "", command: "PLAY_PAUSE", room: false, tint: GREEN },
    { label: "Next", icon: "⏭", topic: "", command: "NEXT", room: false },
    { label: "AUDIO PWR", icon: "", glyph: "speakerPower", topic: "audio", command: "on/off", room: true, tint: RED },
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
        out.push(it);
      }
  return out;
}
