// Small line icons for buttons that are icon-only on a phone (or always),
// drawn in currentColor so they follow the button's text colour -- emoji
// render in whatever palette and size the phone's emoji font picks.

export type IconName = "today" | "month" | "week" | "day" | "calendars" | "reorder" | "columns" | "search"
  | "mouse" | "pcSound" | "keyboard" | "left" | "right" | "winLeft" | "winRight" | "maximize" | "scroll"
  | "settings" | "prev" | "next" | "play" | "pause" | "moveTo" | "download" | "upload" | "music" | "trash" | "close"
  | "block" | "eye" | "eyeOff" | "plus" | "edit" | "pie" | "all" | "clock" | "carrot" | "cart" | "lock" | "more" | "check" | "folderPlus" | "folder" | "tick" | "archive" | "unarchive"
  | "categories" | "payments" | "chart" | "income" | "spending" | "transfer" | "extract" | "phone" | "phoneOff" | "sync" | "restart" | "shuffle" | "restore" | "share";

const PATHS: Record<IconName, JSX.Element> = {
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
  mouse: <><rect x="6" y="3" width="12" height="18" rx="6" /><path d="M12 7v4" /></>,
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

export function Icon({ name, size = 16, className = "nav-icon" }: { name: IconName; size?: number; className?: string }) {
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
