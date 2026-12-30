// Small line icons for buttons that are icon-only on a phone (or always),
// drawn in currentColor so they follow the button's text colour -- emoji
// render in whatever palette and size the phone's emoji font picks.

/** The icons' colours, as tab rows tint them (on a tab that is not the
 *  active one: that one's red takes the icon white, styles.css). */
export const TINT = {
  teal: "#7fd1c7", blue: "#7fb4ff", sky: "#8fd8ff", amber: "#f2c46d", orange: "#ffb27f",
  green: "#9fd67f", violet: "#c9a2ff", pink: "#ff9fc4", coral: "#ff9a8a",
} as const;

export type IconName = "speakerPower" | "mouseRight" | "today" | "month" | "week" | "day" | "calendars" | "reorder" | "columns" | "search"
  | "mouse" | "pcSound" | "keyboard" | "left" | "right" | "winLeft" | "winRight" | "maximize" | "scroll"
  | "settings" | "prev" | "next" | "play" | "pause" | "moveTo" | "download" | "upload" | "music" | "trash" | "close" | "thumbDown"
  | "block" | "eye" | "eyeOff" | "plus" | "edit" | "pie" | "all" | "clock" | "carrot" | "cart" | "lock" | "more" | "check" | "folderPlus" | "folder" | "tick" | "snow" | "archive" | "unarchive"
  | "categories" | "payments" | "chart" | "income" | "spending" | "transfer" | "extract" | "phone" | "phoneOff" | "sync" | "restart" | "shuffle" | "restore" | "share"
  | "panelControls" | "panelCharts" | "panelPersonal" | "panelFood" | "panelHome" | "panelMedia"
  | "sunCloud" | "cloudRain" | "thermometer" | "table" | "euro" | "coins" | "sofa"
  | "film" | "image" | "files" | "magnet" | "tv" | "headphones" | "inbox" | "sprout" | "speaker" | "laptop" | "voice" | "shield" | "remote" | "bulb" | "fan" | "mic" | "send" | "compose" | "bullet";

const PATHS: Record<IconName, JSX.Element> = {
  // Bullet, the app at /bullet (UsersAdmin.tsx).
  bullet: <path transform="rotate(45 12 12)" d="M8.5 9c0-3.5 1.6-6 3.5-7.5 1.9 1.5 3.5 4 3.5 7.5v10h-7ZM8.5 9.5h7M7.5 22h9" />,
  // The voice chat (VoiceChat.tsx).
  mic: <><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3M9 21h6" /></>,
  compose: <><path d="M12 4.5H6.5a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V12" /><path d="M17.8 3.7a1.8 1.8 0 0 1 2.5 2.5L12.6 14l-3.4.9.9-3.4Z" /></>,
  send: <path d="M4 12 20 4l-5 16-3.5-6.5ZM11.5 13.5 20 4" />,
  // The top bar's panels (App.tsx): emoji there clashed with the active
  // button's red; these take the button's colour instead.
  panelControls: <><path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1" /><circle cx="15" cy="6" r="2" /><circle cx="9" cy="12" r="2" /><circle cx="17" cy="18" r="2" /></>,
  panelCharts: <path d="M4 4v16h16M7.5 15l3.5-4.5 3 3L19 7" />,
  panelPersonal: <><rect x="5" y="3" width="14" height="18" rx="2" /><path d="M8.5 7.5h7M9 12h.01M12 12h.01M15 12h.01M9 15h.01M12 15h.01M15 15h.01M9 18h.01M12 18h.01M15 18h.01" /></>,
  panelFood: <path d="M7 3v6a2 2 0 0 0 4 0V3M9 3v18M17 21V3c-2 1.5-3 4-3 8.5h3" />,
  shield: <><path d="M12 3 5 6v5.5c0 4.3 2.9 7.9 7 9.5 4.1-1.6 7-5.2 7-9.5V6Z" /><path d="m9 12 2 2 4-4" /></>,
  panelHome: <><path d="M3 11.5 12 4l9 7.5" /><path d="M5.5 9.5V20h13V9.5" /><path d="M10 20v-5h4v5" /></>,
  panelMedia: <><rect x="3" y="5" width="18" height="14" rx="2" /><path d="M10 9.2v5.6l4.8-2.8Z" fill="currentColor" /></>,
  // The panels' own tabs (TabMenu, Personal's and Media's tab rows), for the
  // same reason.
  sunCloud: <><path d="M7.5 2.5V4M2.5 7.5H4M3.9 3.9l1 1M11.1 3.9l-1 1" /><path d="M4.6 10.6A3.5 3.5 0 1 1 10.7 6.6" />
    <path d="M8 20h9.5a3.5 3.5 0 0 0 .3-7A5 5 0 0 0 8.2 12 4 4 0 0 0 8 20Z" /></>,
  cloudRain: <><path d="M7 15.5a4 4 0 0 1-.4-8A6 6 0 0 1 18 8.5a3.5 3.5 0 0 1 0 7Z" /><path d="M8.5 18.5 7.5 21M12.5 18.5l-1 2.5M16.5 18.5l-1 2.5" /></>,
  thermometer: <><path d="M10 13.5V5a2 2 0 0 1 4 0v8.5a4 4 0 1 1-4 0Z" /><path d="M12 9.5V17" /></>,
  table: <><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M3 9.5h18M3 14.75h18M9 9.5V20" /></>,
  euro: <><circle cx="12" cy="12" r="9" /><path d="M15.5 8.8a4.5 4.5 0 1 0 0 6.4M7 11h6.5M7 13.5h5" /></>,
  coins: <><ellipse cx="9" cy="6.5" rx="6" ry="2.5" /><path d="M3 6.5v4.5c0 1.4 2.7 2.5 6 2.5" />
    <ellipse cx="15" cy="13" rx="6" ry="2.5" /><path d="M9 13v4.5c0 1.4 2.7 2.5 6 2.5s6-1.1 6-2.5V13" /></>,
  sofa: <><path d="M5 11V8a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v3" />
    <path d="M3 13a2 2 0 0 1 4 0v1h10v-1a2 2 0 0 1 4 0v4a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z" /><path d="M5.5 18v2M18.5 18v2" /></>,
  film: <><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M7 4v16M17 4v16M3 8h4M3 12h4M3 16h4M17 8h4M17 12h4M17 16h4" /></>,
  image: <><rect x="3" y="4" width="18" height="16" rx="2" /><circle cx="8.5" cy="9.5" r="1.5" /><path d="m21 15-5-5-9 10" /></>,
  files: <><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" /><path d="M3 10.5h18" /></>,
  magnet: <><path d="M5 4v7a7 7 0 0 0 14 0V4h-4v7a3 3 0 0 1-6 0V4Z" /><path d="M5 8h4M15 8h4" /></>,
  tv: <><rect x="3" y="7" width="18" height="13" rx="2" /><path d="m8 3 4 4 4-4" /></>,
  headphones: <><path d="M4 16v-4a8 8 0 0 1 16 0v4" /><rect x="3" y="14" width="4" height="6" rx="1.5" /><rect x="17" y="14" width="4" height="6" rx="1.5" /></>,
  // Controls' modes.
  sprout: <><path d="M12 21v-9" /><path d="M12 12C12 8 9.5 5.5 4.5 5.5 4.5 10 7 12 12 12Z" /><path d="M12 14.5c0-3.5 2.2-6 7.5-6 0 4-2.5 6-7.5 6Z" /></>,
  speaker: <><path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4Z" /><path d="M15.5 9a4 4 0 0 1 0 6M18.5 6.5a7.5 7.5 0 0 1 0 11" /></>,
  laptop: <><rect x="5" y="5" width="14" height="10" rx="1.5" /><path d="M2.5 19h19l-2-4h-15Z" /></>,
  voice: <><path d="M14 20v-2.5h2a1.5 1.5 0 0 0 1.5-1.5v-2.5l1.5-.5-1.5-3A7 7 0 1 0 7 15.5V20" /><path d="M20 7.5a5 5 0 0 1 1 3M21.5 5a8 8 0 0 1 1 3" /></>,
  inbox: <><path d="M3 13l2.5-8h13L21 13v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z" /><path d="M3 13h5l1.5 2.5h5L16 13h5" /></>,
  today: <><circle cx="12" cy="12" r="8" /><circle cx="12" cy="12" r="2.5" fill="currentColor" /></>,
  month: <><rect x="3" y="4" width="18" height="17" rx="2" /><path d="M3 9h18M9 9v12M15 9v12M3 15h18" /></>,
  // One day: the calendar page with a single block.
  day: <><rect x="3" y="4" width="18" height="17" rx="2" /><path d="M3 9h18" /><rect x="8" y="12" width="8" height="6" rx="1" /></>,
  week: <><rect x="3" y="4" width="18" height="17" rx="2" /><path d="M3 9h18M7.5 9v12M12 9v12M16.5 9v12" /></>,
  calendars: <><path d="M12 3 2 8l10 5 10-5-10-5Z" /><path d="m2 12.5 10 5 10-5" /><path d="m2 17 10 5 10-5" /></>,
  reorder: <path d="M7 20V4M3 8l4-4 4 4M17 4v16M13 16l4 4 4-4" />,
  columns: <><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M9 4v16M15 4v16" /></>,
  search: <><circle cx="10.5" cy="10.5" r="6" /><path d="M15 15l5 5" /></>,
  // The PC's sound on this device: a screen giving out sound.
  pcSound: <><rect x="2" y="4" width="14" height="10" rx="1.5" /><path d="M6 18h6M9 14v4M19 7.5a4 4 0 0 1 0 5M21.5 5a7.5 7.5 0 0 1 0 10" /></>,
  bulb: <><path d="M9 18h6M10 21h4" /><path d="M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3Z" /></>,
  fan: <><circle cx="12" cy="12" r="1.5" /><path d="M12 10.5C11 6 12.5 3 15 3.5c2 .4 1.5 4-1.5 7M13.5 12c4.5-1 7.5.5 7 3-.4 2-4 1.5-7-1.5M12 13.5c1 4.5-.5 7.5-3 7-2-.4-1.5-4 1.5-7M10.5 12C6 13 3 11.5 3.5 9c.4-2 4-1.5 7 1.5" /></>,
  remote: <><rect x="7" y="2.5" width="10" height="19" rx="3" /><circle cx="12" cy="8" r="2" /><path d="M10 13.5h.01M14 13.5h.01M10 16.5h.01M14 16.5h.01" /></>,
  mouse: <><rect x="6" y="3" width="12" height="18" rx="6" /><path d="M12 7v4" /></>,
  // A right click: the mouse, its right button pressed.
  mouseRight: <><rect x="6" y="3" width="12" height="18" rx="6" /><path d="M6 10h12M12 3v7" /><path d="M12 3a6 6 0 0 1 6 6v1h-6Z" fill="currentColor" /></>,
  // Turning the speakers on or off: a speaker cabinet, a power symbol beside it.
  speakerPower: <><rect x="2.5" y="3" width="11" height="18" rx="2" /><circle cx="8" cy="14.5" r="3" /><circle cx="8" cy="7.5" r="1" />
    <path d="M18.5 9.5v4M16.2 11.4a3.6 3.6 0 1 0 4.6 0" /></>,
  keyboard: <><rect x="2" y="6" width="20" height="12" rx="2" /><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10" /></>,
  left: <path d="M19 12H5M11 6l-6 6 6 6" />,
  right: <path d="M5 12h14M13 6l6 6-6 6" />,
  winLeft: <><path d="M4 4v16" /><path d="M20 12H9M14 7l-5 5 5 5" /></>,
  winRight: <><path d="M20 4v16" /><path d="M4 12h11M10 7l5 5-5 5" /></>,
  maximize: <path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" />,
  scroll: <path d="M12 3v18M8 7l4-4 4 4M8 17l4 4 4-4" />,
  // The player's: filled, and centred on the box's middle by their weight
  // (a font's ⏮ ▶ ⏭ sit off-centre in their own glyph boxes).
  prev: <><path d="M6.5 6v12" /><path d="M18 6.5 9.5 12l8.5 5.5Z" fill="currentColor" /></>,
  shuffle: <><path d="M4 7h3c2.2 0 3.3 1.2 4.6 3.8S14.3 17 16.8 17H20" /><path d="M4 17h3c1.3 0 2.2-.5 3-1.6" />
    <path d="M13.9 8.6C14.7 7.5 15.6 7 16.8 7H20" /><path d="M17.5 4.5 20 7l-2.5 2.5" /><path d="M17.5 14.5 20 17l-2.5 2.5" /></>,
  next: <><path d="M17.5 6v12" /><path d="M6 6.5l8.5 5.5L6 17.5Z" fill="currentColor" /></>,
  play: <path d="M8.5 5.5v13l10-6.5Z" fill="currentColor" />,
  pause: <path d="M9 6.5v11M15 6.5v11" strokeWidth="3.2" />,
  moveTo: <><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" /><path d="M9 13h7M13 10l3 3-3 3" /></>,
  download: <path d="M12 4v11M7 10l5 5 5-5M5 20h14" />,
  upload: <path d="M12 15V4M7 9l5-5 5 5M5 20h14" />,
  music: <><path d="M9 18V5l11-2v13" /><circle cx="6" cy="18" r="3" /><circle cx="17" cy="16" r="3" /></>,
  // A video's tracks pulled out of it: a film frame, a sound wave leaving it.
  extract: <><rect x="2" y="5" width="11" height="14" rx="1.5" /><path d="M5 5v14M10 5v14" /><path d="M16 9v6M19 7v10M22 10v4" /></>,
  trash: <path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6" />,
  close: <path d="M6 6l12 12M18 6 6 18" />,
  thumbDown: <><path d="M17 14V3" /><path d="M9 18l1-4H4.5a2 2 0 0 1-1.9-2.6l2.3-7A2 2 0 0 1 6.8 3H19a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-2.5a2 2 0 0 0-1.8 1.1L12 21a3 3 0 0 1-3-3Z" /></>,
  block: <><circle cx="12" cy="12" r="8.5" /><path d="M6 6l12 12" /></>,
  eye: <><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z" /><circle cx="12" cy="12" r="3" /></>,
  eyeOff: <><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z" /><circle cx="12" cy="12" r="3" /><path d="M4 4l16 16" /></>,
  plus: <path d="M12 5v14M5 12h14" />,
  // Food's ingredients and grocery list.
  carrot: <><path d="M2.3 21.7s9.9-3.5 12.7-6.4a4.5 4.5 0 0 0-6.4-6.4C5.8 11.8 2.3 21.7 2.3 21.7ZM8.6 14l-2-2M15.3 15l-2.4-2.4" />
    <path d="M22 9s-1.3-2-3.5-2C16.9 7 15 9 15 9s1.3 2 3.5 2S22 9 22 9ZM15 2s-2 1.3-2 3.5S15 9 15 9s2-1.8 2-3.5C17 3.3 15 2 15 2Z" /></>,
  cart: <><circle cx="8" cy="20.5" r="1.3" /><circle cx="18" cy="20.5" r="1.3" /><path d="M2 3h2.5l2.4 11.4a2 2 0 0 0 2 1.6h8.9a2 2 0 0 0 1.9-1.5L21.5 7H5.6" /></>,
  more: <><circle cx="12" cy="5" r="1.6" fill="currentColor" /><circle cx="12" cy="12" r="1.6" fill="currentColor" /><circle cx="12" cy="19" r="1.6" fill="currentColor" /></>,
  // Earth sync's "keep on phone" (the Documents tab).
  phone: <><rect x="6.5" y="2.5" width="11" height="19" rx="2" /><path d="M11 18.5h2" /></>,
  phoneOff: <><rect x="6.5" y="2.5" width="11" height="19" rx="2" /><path d="M11 18.5h2M3 3l18 18" /></>,
  // The phone folder sync's Sync now and Start over (SettingsDialog).
  sync: <path d="M20 11a8 8 0 0 0-14.7-4.4L4 8M4 4v4h4M4 13a8 8 0 0 0 14.7 4.4L20 16M20 20v-4h-4" />,
  restart: <path d="M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5" />,
  restore: <path d="M9 14 4 9l5-5M4 9h10.5a5.5 5.5 0 0 1 0 11H11" />,
  // Android's share mark: three dots, joined.
  share: <><circle cx="18" cy="5" r="2.5" /><circle cx="6" cy="12" r="2.5" /><circle cx="18" cy="19" r="2.5" /><path d="M8.2 10.8l7.6-4.4M8.2 13.2l7.6 4.4" /></>,
  snow: <path d="M12 3v18M4.2 7.5l15.6 9M19.8 7.5l-15.6 9M9.5 4.5 12 7l2.5-2.5M9.5 19.5 12 17l2.5 2.5" />,
  tick: <path d="M5 12.5l4.5 4.5L19 7.5" />,
  archive: <><rect x="3" y="4" width="18" height="4" rx="1" /><path d="M5 8v11a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8M10 12h4" /></>,
  unarchive: <><rect x="3" y="4" width="18" height="4" rx="1" /><path d="M5 8v11a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8M12 18v-6M9.5 14.5 12 12l2.5 2.5" /></>,
  check: <><rect x="3.5" y="3.5" width="17" height="17" rx="3" /><path d="M8 12.5l3 3 5-6" /></>,
  folder: <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />,
  folderPlus: <><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" /><path d="M12 10.5v5M9.5 13h5" /></>,
  lock: <><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V7.5a4 4 0 0 1 8 0V11" /></>,
  clock: <><circle cx="12" cy="12" r="8.5" /><path d="M12 7v5l3.5 2" /></>,
  all: <path d="M12 20V9M7 14l5-5 5 5M5 4h14" />,
  pie: <><path d="M21 12A9 9 0 1 1 12 3v9Z" /><path d="M15 3.5A9 9 0 0 1 20.5 9H15Z" /></>,
  edit: <path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16Z M13.5 6.5l4 4" />,
  categories: <><rect x="4" y="4" width="6" height="6" rx="1" /><rect x="14" y="4" width="6" height="6" rx="1" /><rect x="4" y="14" width="6" height="6" rx="1" /><circle cx="17" cy="17" r="3" /></>,
  payments: <><path d="M10 6h10M10 12h10M10 18h10" /><circle cx="5" cy="6" r="1.3" fill="currentColor" /><circle cx="5" cy="12" r="1.3" fill="currentColor" /><circle cx="5" cy="18" r="1.3" fill="currentColor" /></>,
  chart: <path d="M4 20h16M6 20v-6M10 20V8M14 20v-9M18 20V5" />,
  income: <path d="M3 17l6-6 4 4 8-8M15 7h6v6" />,
  spending: <path d="M3 7l6 6 4-4 8 8M15 17h6v-6" />,
  transfer: <path d="M4 9h15M15 5l4 4-4 4M20 15H5M9 11l-4 4 4 4" />,
  settings: <><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" /></>,
};

export function Icon({ name, size = 16, className = "nav-icon" }: { name: IconName; size?: number | string; className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor"
         strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      {PATHS[name]}
    </svg>
  );
}

/** Upload files into a folder by picking them -- a phone has no drag and
 *  drop, which is how they go in everywhere else. */
export function UploadButton({ onFiles, title, className = "" }: {
  onFiles: (files: File[]) => void; title: string; className?: string;
}) {
  return (
    <label className={"upload-pick " + className} title={title} onClick={(e) => e.stopPropagation()}>
      <Icon name="upload" size={16} className="" />
      <input type="file" multiple hidden onChange={(e) => {
        const files = Array.from(e.target.files ?? []);
        e.target.value = "";
        if (files.length) onFiles(files);
      }} />
    </label>
  );
}
