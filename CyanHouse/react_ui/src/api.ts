import type { VaultFile } from "./vault";
import { useEffect, useState, useSyncExternalStore } from "react";
import { onAuthFailed } from "./auth";
import { translate } from "./i18n";
import { ApiError, apiError, serverText } from "./serverText";
import { send as sendNative } from "./native";

export type ColType = "number" | "text" | "bool" | "enum";

export interface Column {
  key: string;
  name: string;
  description: string;
  unit: string;
  type: ColType;
  position: number;
  options: string[];
}

export interface DayRow {
  date: string;
  values: Record<string, unknown>;
}

export interface MonthData {
  month: string;
  columns: Column[];
  units: string[];
  rows: DayRow[];
  version: number;
}

export interface City {
  key: string;
  city_name: string;
  country: string;
  flag: string;
  color: string;
  default: boolean;
}

export interface Variable {
  key: string;
  label: string;
  unit: string;
  group: string;
  default: boolean;
  description: string;
}

export interface EnvBootstrap {
  cities: City[];
  variables: Variable[];
  min_date: string | null;
  max_date: string | null;
  weather_version: number;
}

export interface SeriesResponse {
  resample: string;
  start: string;
  end: string;
  series: Record<string, Record<string, (number | null)[] | string[]>>;
}

export interface Stock {
  isin: string;
  name: string;
  /** Span of the daily history; null until its first download is done. */
  min_date: string | null;
  max_date: string | null;
  /** The latest close -- today's last tick once there is one -- and its day. */
  last: number | null;
  last_date: string | null;
  prev_close: number | null;
  /** Its history is being downloaded (just added). */
  loading: boolean;
  /** Moves when this stock gets new ticks or its history: refetch its chart. */
  rev: number;
}

export interface StocksList {
  today: string;
  stocks: Stock[];
}

export type StockResample = "ticks" | "daily" | "weekly";

/** A buy (shares > 0) or sell (< 0) at the price per share given with it
 *  (`exact`), or else its day's close -- null until the stock's history is
 *  there. */
export interface Transaction {
  id: number;
  isin: string;
  name: string;
  date: string;
  shares: number;
  price: number | null;
  exact: boolean;
  amount: number | null;
}

/** A dividend: what reached the account and the tax withheld from it, in €.
 *  The two together count as realised profit. */
export interface Dividend {
  id: number;
  isin: string;
  name: string;
  date: string;
  received: number;
  tax: number;
}

/** One stock of the portfolio at average cost; the money fields are null
 *  while any of its transactions has no price. */
export interface Holding {
  isin: string;
  name: string;
  shares: number;
  cost: number | null;
  last: number | null;
  value: number | null;
  realised: number | null;
  unrealised: number | null;
}

export interface PortfolioTotals {
  value: number; net: number; invested: number; profit: number;
  realised: number; unrealised: number;
  /** With everything still held sold / on what was realised alone. */
  tax: number; tax_paid: number;
}

export interface Portfolio {
  tax_rate: number;
  /** The gains free of tax, for each year since the first transaction, newest first. */
  allowances: { year: number; amount: number }[];
  transactions: Transaction[];   // newest first
  dividends: Dividend[];         // newest first
  holdings: Holding[];
  totals: PortfolioTotals;
  /** The totals on every trading day since the first transaction. */
  history: { index: string[] } & { [K in keyof PortfolioTotals]: number[] };
  incomplete: boolean;
}

/** Daily bars: one close and volume per date. */
export interface StockBars {
  index: string[];
  close: (number | null)[];
  volume: (number | null)[];
}

/** Today's trades (or those after `since`), and the id to ask after next. */
export interface StockTicks {
  day: string;
  time: string[];
  close: number[];
  volume: number[];
  last_id: number;
}

export interface ForecastBootstrap {
  cities: City[];
  issued_at: Record<string, string | null>;
  dwd_hours: number;
  forecast_version: number;
}

export interface ForecastCitySeries {
  index: string[];
  precip_mm: (number | null)[];
  precip_prob: (number | null)[];
  temperature_c: (number | null)[];
  wind_speed_kmh: (number | null)[];
  cloud_cover_pct: (number | null)[];
  humidity_pct: (number | null)[];
  source: string[];
}

export interface ForecastResponse {
  issued_at: Record<string, string | null>;
  series: Record<string, ForecastCitySeries>;
}

export interface OverviewSegment {
  start: string;
  end: string;
  temperature_c: number | null;
  humidity_pct: number | null;
  cloud_cover_pct: number | null;
  precip_prob: number | null;
  precip_mm: number;
  rain_level: number;
  wind_speed_kmh: number | null;
  wind_level: number;
  solar_light: number;
  source: string | null;
}

export interface OverviewResponse {
  city: string;
  range: "today" | "tomorrow" | "in2days" | "week";
  issued_at: string | null;
  segments: OverviewSegment[];
}

/** The ESP32 boards' sensor data (/api/controls/sensors): device -> route -> its fields. */
export type SensorReading = Record<string, number | string | boolean | null> & {
  at: string | null;
  stale: boolean;
};
export type Sensors = Record<string, Record<string, SensorReading>>;
/** The sensors' last 24 h (/api/controls/sensors/history), one sample a minute:
 *  device -> route -> "t" (epoch seconds) and one value list per field, as long as "t". */
export type SensorHistory = Record<string, Record<string, { t: number[] } & Record<string, (number | null)[]>>>;

export interface ControlsInfo {
  volume?: number;
  // CyanManager's volume levels above 0 (null: its Volume service is off, 0..1 as is)
  steps?: number | null;
  device?: string;
  // Which of CyanManager's Devices outputs is the default one, null for neither
  output?: "speakers" | "headphones" | null;
  // The programs that can play media now, playing first, then paused (left out by a
  // CyanManager that can't list them: not Linux, or older). PLAY/PREV/NEXT take one's id.
  // title/artist: what it plays ("": not said); a browser is one player, on its last tab.
  players?: { id: string; name: string; status: "Playing" | "Paused" | "Stopped"; title?: string; artist?: string }[];
  // The TV, as CyanManager's TV service sees it over the network (null: no such service)
  // sources: its inputs, once it has said them (while on)
  tv?: {
    state: "on" | "standby" | "off" | "unknown";
    source?: string | null;
    sources?: { id: string; name: string }[] | null;
    // the picture mode CyanManager last set: Filmmaker is the dim one
    picture?: "Standard" | "Filmmaker" | null;
  } | null;
  // The mousepad's light, as CyanManager's Lights service last set or read it (null: not known)
  mousepad?: "on" | "off" | null;
}

/** What Claude kept, changed or forgot in the user's memory file while answering. */
export interface AssistantMemory { memory: "add" | "edit" | "remove"; text: string | null; was: string | null }

/** Something Claude prepared to add or edit: saved only once the user confirms it. */
export interface AssistantChange {
  role: "change";
  id: string;
  what: "payment" | "appointment" | "table_day" | "shopping" | "expense" | "dish";
  edit: boolean;
  about?: string;     // what it edits, as it is now
  series?: boolean;   // every repetition of an appointment
  shared?: boolean;   // an appointment others see
  // `text`: a name of the user's own (a table's column); `name`: one of ours, translated here.
  fields: { name?: string; text?: string; before?: string | number | boolean | null; after: string | number | boolean | null }[];
  state: "waiting" | "saving" | "saved" | "cancelled" | "replaced" | "failed";
  error: string;
}

/** The voice chat with Claude (api/services/assistant.py). `turn` moves with every message. */
export interface AssistantChat {
  messages: ({ role: "user" | "claude"; text: string; memory?: AssistantMemory[]; opened?: string[] } | AssistantChange)[];
  phase: "hearing" | "thinking" | null;
  error: string;
  turn: number;
}

async function j<T>(r: Response): Promise<T> {
  if (r.status === 401) {
    onAuthFailed();
    throw new ApiError(401, translate("srv_ui_not_signed_in"));
  }
  if (!r.ok) throw await apiError(r);
  return r.json() as Promise<T>;
}

/** A response's body as bytes, failing the way `j` does. */
async function bytesOf(r: Response): Promise<Uint8Array<ArrayBuffer>> {
  if (r.status === 401) {
    onAuthFailed();
    throw new ApiError(401, translate("srv_ui_not_signed_in"));
  }
  if (!r.ok) throw await apiError(r);
  return new Uint8Array(await r.arrayBuffer());
}

const JSON_HEADERS = { "content-type": "application/json" };

// Per-user data behind a same-origin cookie: never let the browser reuse one
// user's API response for another after a logout / account switch.
const f = (url: string, init: RequestInit = {}) =>
  fetch(url, { cache: "no-store", ...init });

/** A folder of a library, as the share picker sees it (folder_access). */
export interface PrepFolder {
  path: string;
  name: string;
  access?: { level: "none" | "see" | "add" | "manage"; mode: string; owner: string | null };
  vault?: boolean;
}
export interface PrepFolders { area: string; top: PrepFolder["access"] | null; folders: PrepFolder[] }

/** Documents' bin: batches of what was deleted together, newest first. */
export interface DocBinItem { path: string; is_dir: boolean; files: number; size: number; back: boolean }
export interface DocBinBatch { id: string; at: number; expires: number; files: number; size: number; items: DocBinItem[] }
export interface DocBin { days: number; size: number; batches: DocBinBatch[] }
export type BinKind = "documents" | "images";
const BIN_BASE: Record<BinKind, string> = { documents: "/api/doc-bin", images: "/api/images-bin" };

export interface Versions {
  /** Moves on any change to the users (the admin page): /api/me again. */
  users: number;
  diary: number;
  weather: number;
  food: number;
  forecast: number;
  calendar: number;
  /** Bumps when a folder the Media panel shows changes -- the backend
   *  follows them, and the held version request carries it at once. */
  prep: number;
  /** Bumps when the recorder saves ticks, or a stock or its history arrives. */
  stocks: number;
  /** Per user: any finance change, or the daily job writing forecasts. */
  finance: number;
  /** Moves when a figure of the LLM balances changes (checked every minute). */
  balances: number;
  /** Moves on any change to the apartments or their people. */
  apartment_groups: number;
}

/** An apartment of the Apartment tab: a group of users (api/services/apartment.py). */
export interface Apartment {
  id: number; name: string; created_by: string; members: string[]; can_manage: boolean;
  /** The day the Stats count from (YYYY-MM-DD); null: from the first claim. */
  stats_from: string | null;
  /** The day a manager froze its tasks' due days (YYYY-MM-DD); null: they go on. */
  frozen_since: string | null;
}
/** The apartments this user reaches, and whether they may make and change them. */
export interface Apartments { manager: boolean; apartments: Apartment[] }
/** A task of an apartment, or a subtask (parent_id): a tree, as Finance's categories. */
export interface AptTask {
  id: number; parent_id: number | null; name: string; icon: string; sort: number;
  /** How much work it is: the average of everyone's estimates (0-5, one
   *  decimal); null with none yet. */
  effort: number | null;
  /** How many estimates the average is of, and this user's own (null: none). */
  votes: number;
  my_vote: number | null;
  /** "": no repetition; else every `repeat_every` days, weeks or months. */
  repeat: "" | "days" | "weeks" | "months";
  repeat_every: number;
  /** "months": the day of the month (1-31). */
  repeat_day: number | null;
  /** "days" / "weeks": the first time (YYYY-MM-DD); a weekly one's weekday. */
  start_date: string | null;
  /** Free text: what to do and how. */
  description: string;
  /** A repeating one: when it is due next (YYYY-MM-DD), moved on by each claim. */
  next_due: string | null;
}
/** A task done: who, when (local time), and its effort then. */
export interface AptClaim {
  id: number; task_id: number | null; task_name: string; task_icon: string; user: string; claimed_at: string; effort: number;
  /** Thumbs down given to it (each cuts its stars: ½, ¼, then none); my_down: one of them is this user's. */
  downs: number; my_down: boolean;
}
export interface AptBoard {
  /** The server's day the due days are told from (a frozen one counts from it). */
  today: string; frozen_since: string | null;
  tasks: AptTask[]; claims: AptClaim[]; me: string;
  /** This user's most claimed tasks, most first. */
  my_top: number[];
}
type AptTally = { claims: number; effort: number };
/** Per person: the tasks claimed and their effort, this week / month / all time. */
/** A thing to buy for the apartment; bought_by / bought_at: who ticked it, when (null: still to buy). */
export interface AptShopItem {
  id: number; name: string; added_by: string; added_at: string; bought_by: string | null; bought_at: string | null;
}
/** The list: to buy, then bought (the latest 50 unless all were asked); more: some bought ones left out. */
export interface AptShopList { items: AptShopItem[]; more: boolean; me: string }
/** An expense: who paid, on which day, and its items -- each with its price
 *  (itemized; the total is their sum) or just named, with one total. */
export interface AptExpense {
  id: number; user: string; day: string; total_cents: number; itemized: boolean;
  items: { name: string; price_cents: number | null }[];
  created_by: string; created_at: string;
  /** A manager paid it back (who, when); null: still owed to who paid it. */
  paid_back_by: string | null; paid_back_at: string | null;
  /** Last saved (null: never changed since added). */
  updated_by: string | null; updated_at: string | null;
  /** Not paid back, and this user added it, paid it or is a manager. */
  can_edit: boolean;
}
/** The latest 50 expenses (all, when asked); more: older ones left out; me: who asks. */
export interface AptExpenseList { expenses: AptExpense[]; more: boolean; me: string; manager: boolean }
export type AptExpenseBody = {
  paid_by: string; day: string; items: { name: string; price_cents: number | null }[]; total_cents: number | null;
  /** Adding: shopping items it bought, marked bought with it (and only if it is added). */
  shopping_ids?: number[];
};
export interface AptStats {
  since: { week: string; month: string; all: string };
  /** days: each day's stars (YYYY-MM-DD), since stats_from. */
  people: { user: string; week: AptTally; month: AptTally; all: AptTally; days: Record<string, number> }[];
}

/** One provider in /api/balances: its figures once asked, and the last
 *  error (its figures then stay the last good ones). */
interface BalanceSource {
  configured: boolean;
  /** Unix seconds of the last attempt; null: not asked yet. */
  checked: number | null;
  error: string;
}

/** A ChatGPT plan's usage window, as ChatMock last saw it. */
export interface PlanWindow {
  used_percent: number;
  window_minutes: number;
  /** Unix seconds. */
  resets_at: number;
}

/** [unix seconds, value], oldest first. */
export type BalancePoint = [number, number];

export interface Balances {
  /** The last answers. */
  now: {
    openrouter: BalanceSource & { total_usd?: number; used_usd?: number; balance_usd?: number };
    nanogpt: BalanceSource & { balance_usd?: number };
    /** No money here: how much of the plan's windows is used, as of
     *  `captured_at` (unix seconds of the request ChatMock last relayed). */
    chatgpt: BalanceSource & { captured_at?: number; windows?: PlanWindow[] };
  };
  /** Per provider, per figure (balance_usd, used_usd, used_pct_<window minutes>). */
  series: Record<"openrouter" | "nanogpt" | "chatgpt", Record<string, BalancePoint[]>>;
  /** Some of it was made up by scripts/simulate_balances.py. */
  simulated: boolean;
}

// null = every panel (the default, unrestricted); otherwise the explicit
// allowed set. The corresponding APIs are 403'd server-side regardless of
// whether the frontend respects this -- see api/auth.py's require_panel.
export interface Me {
  username: string;
  /** The panels and tabs this user has (null only from an older server:
   *  everything). */
  visible_panels: string[] | null;
  /** The flags this user holds (`admin` among them). Used to hide actions
   *  the user cannot take rather than letting them discover it from a 403. */
  permissions: Record<string, boolean>;
  /** Whether they have set a password of their own (PasswordDialog). */
  has_password?: boolean;
  /** Their picture's URL; null: their initials (Avatar.tsx). */
  avatar?: string | null;
}

/** The admin page (api/routers/admin.py): every user and the matrix of
 *  their permissions -- true for a flag that is on, the GB for a space. */
export interface AdminUser {
  name: string; token: string; admin: boolean; has_password: boolean; created_at: string | null;
  permissions: Record<string, boolean | number>;
  avatar?: string | null;
}
export interface AdminPage {
  me: string;
  users: AdminUser[];
  groups: { group: string; permissions: { name: string; kind: "flag" | "gb" }[] }[];
}

export type RecurFreq = "daily" | "weekly" | "monthly" | "yearly";

export interface Calendar {
  id: number;
  name: string;
  color: string;
  /** Shared with anyone at all (`people` not empty). */
  shared: boolean;
  /** This user may rename, recolour and share it — its owner, or someone
   *  it is shared with to manage (api/services/calendar.py). */
  mine: boolean;
  owner: string;
  /** What this user may do with it. */
  level: CalendarLevel;
  /** Who else it is shared with — sent only to who may change that. */
  people?: Record<string, Exclude<CalendarLevel, "owner">>;
}
export type CalendarLevel = "see" | "edit" | "manage" | "owner";

export interface CalendarEvent {
  id: number;
  owner: string;
  mine: boolean;
  calendar_id: number;
  calendar_name: string;
  calendar_color: string;
  /** This user may change the event: its calendar is theirs, or shared
   *  with them to edit (the name is what it used to mean). */
  calendar_shared: boolean;
  title: string;
  description: string;
  start_date: string;
  end_date: string;
  all_day: boolean;
  start_time: string | null;
  end_time: string | null;
  recur_freq: RecurFreq | null;
  recur_interval: number;
  recur_until: string | null;
  recurring: boolean;
  alarm: boolean;
  // Minutes before the start the alarm rings (0: at the start).
  alarm_lead: number;
  // "" (not acknowledged); else "true" for a plain event or a YYYY-MM-DD
  // date -- the last occurrence acknowledged -- for a recurring one. See
  // alarms.ts for how this decides whether an alarm is currently due.
  alarm_ack: string | null;
  // Set together, cleared together: while alarm_snooze_until (epoch ms) is
  // still in the future AND alarm_snooze_occurrence still matches whichever
  // occurrence is currently due, the alarm stays hidden without being
  // permanently acknowledged. Synced through the backend (not a cookie) so
  // snoozing/closing from one client is reflected on every other.
  alarm_snooze_occurrence: string | null;
  alarm_snooze_until: number | null;
}

export interface MonthEvents {
  month: string;
  events: CalendarEvent[];
  calendar_version: number;
}

export interface EventInput {
  title: string;
  description?: string;
  start_date: string;
  end_date: string;
  all_day?: boolean;
  start_time?: string | null;
  end_time?: string | null;
  calendar_id: number;
  recur_freq?: RecurFreq | null;
  recur_interval?: number;
  recur_until?: string | null;
  alarm?: boolean;
  alarm_lead?: number;
  alarm_ack?: string | null;
  // Patch-only in practice (see alarms.ts) -- a freshly created event has
  // nothing to snooze yet.
  alarm_snooze_occurrence?: string | null;
  alarm_snooze_until?: number | null;
}

export interface MovieItem {
  id: string;
  title: string;
  file: string;
  size: number;
  /** Version of the cover Plex has for this file (see /api/movies/poster),
   *  or null/absent when it has none. */
  poster?: string | null;
}

export interface MovieTrack {
  id: number;
  /** Stable across uploads and deletions, unlike `id`, which is this track's
   *  position in the list. Delays are stored against this. */
  key: string;
  label: string;
  language: string;
  /** Subtitles only: "text" (SRT/ASS) or "image" (PGS/VobSub). Both are
   *  burned into the picture server-side -- the distinction is only there
   *  for the label. */
  kind?: "text" | "image";
  /** Where the track came from: muxed into the file, found next to it in the
   *  movie folder, or uploaded here. Only "uploaded" ones can be deleted --
   *  a file sitting in the library isn't ours to remove. */
  source?: "embedded" | "folder" | "uploaded";
  /** Present only on uploaded tracks; the handle the delete endpoint takes. */
  upload_id?: string;
  default?: boolean;
}

export interface MovieInfo {
  id: string;
  title: string;
  file: string;
  /** Seconds, from ffprobe. The <video> element can't know this -- the
   *  stream it gets is a fragmented MP4 with no index -- so every position
   *  the player shows is measured against this, not video.duration. */
  duration: number;
  size: number;
  video: { codec: string; width: number; height: number; hdr: boolean; pix_fmt: string };
  audio: MovieTrack[];
  subtitles: MovieTrack[];
  /** Selectable output heights. A leading 0 is the "Original" rung: the
   *  video stream is copied to the browser untouched, no re-encoding. Only
   *  present when `remux.ok`. */
  heights: number[];
  /** Whether this file's video can be sent as-is, and if not, why not. */
  remux: { ok: boolean; reason: string };
  encoder: string;
}

/** One browsable folder: the real library, a staging inbox, or the folder an
 *  area's finished films land in. */
/** The film library's key among the Media panel's folders, beside ":music",
 *  ":images" and ":documents" (api/config.py MOVIES_KEY). */
export const MOVIES_KEY = ":movies";

export interface MovieSource {
  key: string;
  label: string;
  /** The label without the area name in front, for when the area is already
   *  named by the button sitting above this one. */
  short: string;
  path: string;
  /** "library" is a library of its own, with no staging pair: the films
   *  (key MOVIES_KEY, shown as covers or a list of films), music and images (browsed
   *  as a tree, like every other folder — a staging inbox, an output, the
   *  series library). */
  kind: "library" | "inbox" | "output";
  /** The folders its things may be moved into, by the move rules in
   *  secrets.json (movie_prep.may_move_between) — among the ones this user sees. */
  moves_to?: string[];
  /** What the folder is for: work waiting, or work finished. The panel
   *  stacks one above the other. */
  role: "todo" | "done";
  /** Which staging area this belongs to; the inbox and the output of one
   *  area share it, which is what pairs them into a column. */
  group: string;
  ready: boolean;
  /** A staging area's icon (secrets.json "icon"), which its tab shows in
   *  place of its name when the tab row is narrow. */
  icon?: string;
  /** Set on the libraries that are not films — the Music, Images and Documents tabs. */
  media?: "music" | "images" | "documents";
  /** What a staging pair holds: films (identify + remux) or songs
   *  (recognise + tag + file — api/services/music_prep.py). */
  type?: "film" | "music";
  /** What the folder is for, per language — secrets.json's `description`,
   *  shown in the panel's help text. */
  description?: Record<string, string>;
}

/** One album a song can be filed under — see api/services/music_prep.py. */
export interface MusicOption {
  recording_id: string;
  release_id: string;
  release_group_id: string;
  artist: string;
  title: string;
  album: string;
  album_artist: string;
  date: string;
  year: string;
  /** Position on the disc (what the file is numbered by)… */
  track: string;
  /** …and the number as printed on the release ("B1" on vinyl). */
  track_label?: string;
  tracks: number;
  disc: number;
  discs: number;
  /** "Album", "Single", "Album + Compilation", … */
  type: string;
  status: string;
  country: string;
  live: boolean;
  /** Where it would be filed, relative to the pair's output. */
  target: string;
}

export interface MusicIdentity {
  path: string;
  song: { artist: string; title: string; album: string; from: "tags" | "name" | "you" };
  options: MusicOption[];
  /** Why the background filing left this song for a person, if it did. */
  review?: string | null;
}

/** The music library, from the files' tags — api/services/music_library.py. */
export interface MusicSong {
  path: string;
  folder: string;
  title: string;
  artist: string;
  album_artist: string;
  album: string;
  track: number;
  disc: number;
  year: string;
  seconds: number;
  size: number;
}

export interface MusicAlbum {
  /** The album's folder, relative to the library: its id. */
  folder: string;
  title: string;
  artist: string;
  year: string;
  tracks: number;
  seconds: number;
  cover: boolean;
}

export interface MusicArtist {
  name: string;
  albums: number;
  tracks: number;
  /** An album folder whose cover stands for the artist, or "". */
  cover: string;
}

export interface MusicLibrary {
  songs: MusicSong[];
  albums: MusicAlbum[];
  artists: MusicArtist[];
}

/** The background filing in one music inbox — see music_prep.auto_status. */
export interface MusicAuto {
  enabled: boolean;
  /** The song it is on right now, relative to the inbox. */
  current: string | null;
  pending: number;
  filed: number;
  /** Songs it left for a person, by path, with the reason. */
  review: Record<string, string>;
}

/** A file a move could not place: the destination already has one. */
export interface MoveConflict {
  /** Where it still is, in the area it came from. */
  path: string;
  /** What it clashed with, in the area it was going to. */
  dest: string;
  size: number | null;
  modified: number;
  dest_size: number | null;
  dest_modified: number;
  /** A file against a folder: only "keep both" can settle it. */
  mixed: boolean;
}

export interface StagingArea {
  name: string;
  inbox: string;
  library: string;
  ready: boolean;
  problem: string;
}

/** One entry in a browsable folder — every file *and* every folder, not just
 *  the films. The list is flat and the panel rebuilds the tree from `path`:
 *  a download can be three levels deep or loose in the root, and assuming a
 *  shape is how a browser ends up hiding things. */
export interface StagedFile {
  /** A video's picked thumbnail (its id), when its owner chose a frame. */
  poster?: string;
  path: string;
  folder: string;
  name: string;
  size: number;
  modified: number;
  /** "vault": an encrypted folder of Documents (VAULT.md), shown as one
   *  entry in the tree -- the panel makes it one out of a folder whose
   *  listing says `vault`. */
  kind: "folder" | "video" | "image" | "audio" | "subtitle" | "text" | "binary" | "vault";
  /** A folder of Documents that is encrypted (api/services/folder_access.py). */
  vault?: boolean;
  readable: boolean;
  /** Folders only: how many entries are directly inside. */
  children?: number;
  /** Folders only: the folder has its own icon (.directory or desktop.ini),
   *  served by prepThumbUrl on the folder's path; this is the icon's time. */
  icon?: number;
  /** Videos only: streamable through the normal player. */
  movie_id?: string;
  /** Pictures in the Images folder, once the server knows them: their size
   *  in pixels, so a tile can be drawn at its shape before it loads. */
  width?: number;
  height?: number;
  /** A folder of the Images or Documents library: who may see it and what
   *  this user may do there (api/services/folder_access.py). */
  access?: FolderAccess;
}

export type AccessLevel = "none" | "see" | "add" | "manage";
export type AccessMode = "public" | "shared" | "private";
export interface FolderAccess {
  mode: AccessMode;
  owner: string | null;
  level: AccessLevel;
  /** The folder the visibility is set on — this one, one above, or none
   *  (public by default). */
  from: string | null;
  /** This user may change who sees it (its owner, or an admin). */
  can_share: boolean;
  /** A user's own folder at the top of the library: never renamed, moved
   *  or deleted. */
  home?: boolean;
}
export interface AccessRule {
  owner?: string;
  visibility?: AccessMode;
  people?: Record<string, "see" | "add" | "manage">;
}
export const ACCESS_RANK: Record<AccessLevel, number> = { none: 0, see: 1, add: 2, manage: 3 };

/** What an upload did with each file it was given. Partial success is normal
 *  — drop a folder's worth of subtitles in and the .nfo among them is named
 *  and skipped rather than failing the batch. */
export interface SubtitleUpload {
  info: MovieInfo;
  accepted: { id: string; name: string; kind: "text" | "image" }[];
  rejected: { name: string; reason: string }[];
}

export interface PrepTrack {
  key: string;
  type: "video" | "audio" | "subtitle";
  index?: number;
  codec: string;
  label: string;
  keep: boolean;
  language: string;
  language_guessed?: boolean;
  delay_ms: number;
  default: boolean;
  external?: string;
  cover_art?: boolean;
  /** Audio only: generate a subtitle in this track's language from it, as
   *  the first stage of the remux (api/services/srt_gen.py). */
  gen_srt?: boolean;
}

/** One entry in the server's remux queue. The server is the record — it
 *  keeps the queue on disk — and every browser only draws it. */
export interface RemuxJob {
  id: string;
  /** Absent on remuxes; "convert" for a FLAC-to-MP3 job, whose `target`
   *  names the files and whose steps are one per file; "extract" for
   *  pulling the tracks out of videos, one step per video. */
  kind?: "convert" | "extract";
  /** The inbox it came from; also the tab it belongs to. */
  area: string;
  fingerprint: string;
  movie_id: string;
  target: string;
  /** The film's folder in the inbox, for recognising it. */
  folder: string;
  output: string;
  by: string;
  created: number;
  started: number | null;
  finished: number | null;
  state: "queued" | "running" | "done" | "failed" | "cancelled";
  phase: "" | "generating" | "muxing" | "verifying" | "tidying" | "converting" | "done";
  /** 1-based; one step per subtitle to generate, then the mux. */
  step?: number;
  steps?: number;
  /** While generating: the language of the subtitle being made. */
  step_label?: string;
  /** While generating: "extracting audio" | "uploading" | "transcribing". */
  detail?: string;
  percent: number | null;
  error: string;
  attempts: number;
  /** Queued only: its place in line, 1 being next. */
  position?: number;
  /** Set when asking to queue a film that already was. */
  already?: boolean;
}

/** A proposed preparation: what the film is, and what the muxed file gets. */
export interface PrepPlan {
  area?: string;
  folder: string;
  video: string;
  /** Where a successful remux lands. Shown before committing, because an
   *  area that omits `library` in secrets.json defaults to the real one. */
  destination?: string;
  movie_id?: string;
  /** What its saved decisions are filed under: the file, not its path. */
  fingerprint?: string;
  /** Whether saved decisions were applied to it. */
  saved?: boolean;
  title: string;
  year: string;
  tmdb_id: number | null;
  target: string;
  duration: number;
  size: number;
  tracks: PrepTrack[];
  junk: string[];
  extra_videos: string[];
  conflicts: string[];
  error?: string;
}

export interface TmdbCandidate {
  id: number;
  title: string;
  original_title: string;
  year: string;
  name: string;
  overview: string;
  poster: string | null;
}

// ── finance (api/services/finance.py) ─────────────────────────────────────
export type Currency = "EUR" | "USD";

export interface FinCategory {
  id: number;
  parent_id: number | null;
  name: string;
  icon: string;
  sort: number;
  archived: boolean;
  /** "account": holds the user's own money (a bank, a wallet);
   *  "investment": so does this, in shares -- worth what the Stocks portfolio
   *  is, and left out of the accounts' totals; "": anything else. Payments in
   *  and out of the two are income and spending. */
  kind: "" | "account" | "investment";
  /** What an account held before its first payment: its balance starts here. */
  initial_cents: number;
  initial_currency: Currency;
}

/** One side of a payment: where (some of) its money came from or went to.
 *  category_id null: outside the books (money coming in from, or going out
 *  to, nowhere). Amounts are whole cents. */
export interface FinLine {
  side: "from" | "to";
  category_id: number | null;
  amount_cents: number;
}

/** Its lines' two sides add up to the same total. */
export interface FinPayment {
  id: number;
  lines: FinLine[];
  currency: Currency;
  justification: string;
  /** Free words to find it by (a person, a thing), in the order given. */
  tags: string[];
}

/** A payment's total: what its "from" side adds up to (as its "to" side does). */
export const finTotal = (p: FinPayment) =>
  p.lines.reduce((n, l) => n + (l.side === "from" ? l.amount_cents : 0), 0);
/** The categories on one side of a payment, in order. */
export const finSide = (p: FinPayment, side: "from" | "to") =>
  p.lines.filter((l) => l.side === side);

export interface FinExecuted extends FinPayment {
  date: string;
}

export interface FinForecast extends FinPayment {
  start_date: string;
  recur_freq: RecurFreq | null;
  recur_interval: number;
  recur_until: string | null;
  /** The last due date already written as a payment. */
  generated_until: string | null;
  /** Its event in the Calendar (null: none, or deleted there since). */
  calendar: FinCalendarLink | null;
}

/** A forecast's event in the Calendar: where it is filed, and its alarm —
 *  `alarm_lead` minutes before `time` (all day when there is no alarm). */
export interface FinCalendarLink {
  calendar_id: number;
  alarm: boolean;
  alarm_lead: number;
  time: string | null;
  /** The event's own, as the form wrote them (in the language it was in). */
  title?: string;
  description?: string;
}

export interface FinSnapshot {
  /** The finance counter (as /api/version's) this snapshot reflects. */
  version: number;
  categories: FinCategory[];
  forecasts: FinForecast[];
  /** Every payment, newest first. */
  executed: FinExecuted[];
  /** EUR -> USD rates ([date, dollars per euro], oldest first) from the
   *  one in force at the oldest dollar payment to the newest published. */
  eur_usd: [string, number][];
}

export type FinKind = "categories" | "forecasts" | "executed";

/** The server monitor (MonitorPage, api/routers/monitor.py). */
export interface MonitorOverview {
  now: number; since: number; hours: number; step: number;
  summary: { requests: number; ips: number; users: number; errors: number; writes: number; suspect: number; suspect_ips: number };
  endpoints: { endpoint: string; label: string; requests: number; ips: number; last: number; users: string[]; failed: number }[];
  users: { user: string; requests: number; writes: number; last: number; ips: string[]; endpoints: string[]; only_inferred: boolean;
           last_op: { method: string; path: string; endpoint: string; status: number; last_ts: number } | null }[];
  ever: { user: string; first_ts: number; last_ts: number; last_ip: string; last_host: string; last_method: string;
          last_path: string; last_endpoint: string; total: number }[];
  suspects: { ip: string; requests: number; first: number; last: number; hosts: string[]; statuses: number[]; ua: string;
              claimed: string[]; paths: string[]; known_user: string | null }[];
  timeline: { t: number; requests: number; activity: number; suspect: number }[];
}
export interface MonitorRow {
  last_ts: number; ip: string; user: string; inferred: number; host: string; method: string; path: string; status: number;
  endpoint: string; kind: string; n: number; bytes: number; rt_max: number; ua: string; claimed: string;
}

export const api = {
  version: () => f("/api/version").then(j<Versions>),
  monitor: (hours: number) => f(`/api/monitor?hours=${hours}`).then(j<MonitorOverview>),
  monitorRequests: (hours: number, kinds: string[], filter: { user?: string; ip?: string; endpoint?: string }) => {
    const q = new URLSearchParams({ hours: String(hours), kinds: kinds.join(",") });
    for (const [k, v] of Object.entries(filter)) if (v) q.set(k, v);
    return f(`/api/monitor/requests?${q}`).then(j<{ rows: MonitorRow[] }>);
  },

  // Every finance change replies with the full snapshot.
  finance: () => f("/api/finance").then(j<FinSnapshot>),
  financeCreate: (kind: FinKind, body: object) =>
    f(`/api/finance/${kind}`,
      { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) }).then(j<FinSnapshot>),
  financeUpdate: (kind: FinKind, id: number, body: object) =>
    f(`/api/finance/${kind}/${id}`,
      { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(body) }).then(j<FinSnapshot>),
  financeMove: (parent_id: number | null, ids: number[]) =>
    f("/api/finance/categories/order",
      { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ parent_id, ids }) }).then(j<FinSnapshot>),
  financeDelete: (kind: FinKind, id: number) =>
    f(`/api/finance/${kind}/${id}`, { method: "DELETE" }).then(j<FinSnapshot>),
  me: () => f("/api/me").then(j<Me>),
  /** Every user's picture that is set, by name (the rest: their initials). */
  avatars: () => f("/api/avatars").then(j<Record<string, string>>),
  /** A user's picture (base64), or null: back to the initials. Theirs, or anyone's for an admin. */
  setAvatar: (name: string, image: string | null) =>
    f(`/api/avatar/${encodeURIComponent(name)}`,
      { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ image }) }).then(j<{ avatar: string | null }>),
  adminUsers: () => f("/api/admin/users").then(j<AdminPage>),
  adminAddUser: (name: string) =>
    f("/api/admin/users", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ name }) }).then(j<AdminPage>),
  adminRemoveUser: (name: string) =>
    f(`/api/admin/users/${encodeURIComponent(name)}`, { method: "DELETE" }).then(j<AdminPage>),
  adminNewToken: (name: string) =>
    f(`/api/admin/users/${encodeURIComponent(name)}/token`, { method: "POST" }).then(j<AdminPage>),
  /** The page's Save: every change at once, or none of them. */
  adminSave: (changes: { permissions: { user: string; name: string; value: boolean | number }[];
                         admins: { user: string; admin: boolean }[] }) =>
    f("/api/admin/users", { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify(changes) }).then(j<AdminPage>),
  balances: (days: number) => f(`/api/balances?days=${days}`).then(j<Balances>),
  setPassword: (password: string) =>
    f("/api/password", { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ password }) })
      .then(j<{ has_password: boolean }>),
  removePassword: () => f("/api/password", { method: "DELETE" }).then(j<{ has_password: boolean }>),

  envBootstrap: () => f("/api/environment/bootstrap").then(j<EnvBootstrap>),
  series: (q: Record<string, string>) =>
    f("/api/environment/series?" + new URLSearchParams(q)).then(j<SeriesResponse>),
  refresh: () => f("/api/environment/refresh", { method: "POST" }).then(j<EnvBootstrap>),

  stocks: () => f("/api/stocks").then(j<StocksList>),
  addStock: (isin: string) =>
    f("/api/stocks", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ isin }) })
      .then(j<{ isin: string; name: string }>),
  reorderStocks: (isins: string[]) =>
    f("/api/stocks/order", { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ isins }) })
      .then(j<object>),
  removeStock: (isin: string) =>
    f(`/api/stocks/${encodeURIComponent(isin)}`, { method: "DELETE" }).then(j<object>),
  portfolio: () => f("/api/stocks/portfolio").then(j<Portfolio>),
  /** `amount`: what all the shares cost or brought, in €. */
  addTransaction: (t: { isin: string; date: string; shares: number; amount: number }) =>
    f("/api/stocks/portfolio", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(t) })
      .then(j<object>),
  /** `amount` null: at the day's close. */
  updateTransaction: (id: number, t: { isin: string; date: string; shares: number; amount: number | null }) =>
    f(`/api/stocks/portfolio/${id}`, { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify(t) })
      .then(j<object>),
  deleteTransaction: (id: number) =>
    f(`/api/stocks/portfolio/${id}`, { method: "DELETE" }).then(j<object>),
  addDividend: (d: { isin: string; date: string; received: number; tax: number }) =>
    f("/api/stocks/dividends", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(d) })
      .then(j<object>),
  updateDividend: (id: number, d: { isin: string; date: string; received: number; tax: number }) =>
    f(`/api/stocks/dividends/${id}`, { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify(d) })
      .then(j<object>),
  deleteDividend: (id: number) =>
    f(`/api/stocks/dividends/${id}`, { method: "DELETE" }).then(j<object>),
  setAllowance: (year: number, amount: number) =>
    f("/api/stocks/portfolio/allowance", { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ year, amount }) })
      .then(j<object>),
  setTaxRate: (tax_rate: number) =>
    f("/api/stocks/portfolio/tax", { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ tax_rate }) })
      .then(j<object>),
  stockBars: (q: { isins: string; start: string; end: string }) =>
    f("/api/stocks/series?" + new URLSearchParams({ ...q, resample: "daily" }))
      .then(j<{ series: Record<string, StockBars> }>),
  stockTicks: (q: { isins: string; since: string }) =>
    f("/api/stocks/series?" + new URLSearchParams({ ...q, resample: "ticks" }))
      .then(j<{ series: Record<string, StockTicks> }>),

  forecastBootstrap: () => f("/api/forecast/bootstrap").then(j<ForecastBootstrap>),
  forecast: (cities: string) =>
    f("/api/forecast/series?" + new URLSearchParams({ cities })).then(j<ForecastResponse>),
  forecastRefresh: () =>
    f("/api/forecast/refresh", { method: "POST" }).then(j<ForecastBootstrap>),
  forecastOverview: (city: string, range: "today" | "tomorrow" | "in2days" | "week") =>
    f("/api/forecast/overview?" + new URLSearchParams({ city, range })).then(j<OverviewResponse>),

  calendars: () => f("/api/calendar/calendars").then(j<Calendar[]>),
  createCalendar: (name: string, color?: string, shared?: boolean) =>
    f("/api/calendar/calendars", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ name, color, shared }) }).then(j<Calendar[]>),
  patchCalendar: (id: number, body: { name?: string; color?: string; shared?: boolean }) =>
    f(`/api/calendar/calendars/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(body) }).then(j<Calendar[]>),
  apartments: () => f("/api/apartment/apartments").then(j<Apartments>),
  apartmentCandidates: () => f("/api/apartment/apartments/candidates").then(j<string[]>),
  createApartment: (body: { name: string; members: string[] }) =>
    f("/api/apartment/apartments", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) })
      .then(j<Apartments & { created: number }>),
  updateApartment: (id: number, body: { name?: string; members?: string[]; stats_from?: string | null; frozen?: boolean }) =>
    f(`/api/apartment/apartments/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(body) }).then(j<Apartments>),
  deleteApartment: (id: number) =>
    f(`/api/apartment/apartments/${id}`, { method: "DELETE" }).then(j<Apartments>),
  aptTasks: (apt: number) => f(`/api/apartment/apartments/${apt}/tasks`).then(j<AptTask[]>),
  createAptTask: (apt: number, body: Omit<AptTask, "id" | "sort" | "next_due" | "effort" | "votes" | "my_vote">) =>
    f(`/api/apartment/apartments/${apt}/tasks`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) }).then(j<AptTask[]>),
  updateAptTask: (apt: number, id: number, body: Partial<Omit<AptTask, "id" | "sort" | "next_due" | "effort" | "votes" | "my_vote">>) =>
    f(`/api/apartment/apartments/${apt}/tasks/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(body) }).then(j<AptTask[]>),
  moveAptTasks: (apt: number, parent_id: number | null, ids: number[]) =>
    f(`/api/apartment/apartments/${apt}/tasks/move`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ parent_id, ids }) }).then(j<AptTask[]>),
  deleteAptTask: (apt: number, id: number) =>
    f(`/api/apartment/apartments/${apt}/tasks/${id}`, { method: "DELETE" }).then(j<AptTask[]>),
  aptAllClaims: (apt: number) => f(`/api/apartment/apartments/${apt}/claims?all=true`).then(j<AptClaim[]>),
  aptClaims: (apt: number, limit: number, before?: number) =>
    f(`/api/apartment/apartments/${apt}/claims?limit=${limit}${before != null ? `&before=${before}` : ""}`).then(j<AptClaim[]>),
  aptStats: (apt: number) => f(`/api/apartment/apartments/${apt}/stats`).then(j<AptStats>),
  aptBoard: (apt: number) => f(`/api/apartment/apartments/${apt}/board`).then(j<AptBoard>),
  voteAptEffort: (apt: number, id: number, effort: number | null) =>
    f(`/api/apartment/apartments/${apt}/tasks/${id}/effort`, { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ effort }) })
      .then(j<AptTask[]>),
  claimAptTasks: (apt: number, ids: number[]) =>
    f(`/api/apartment/apartments/${apt}/claims`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ ids }) }).then(j<AptBoard>),
  claimAptTask: (apt: number, id: number) =>
    f(`/api/apartment/apartments/${apt}/tasks/${id}/claim`, { method: "POST" }).then(j<AptBoard>),
  downAptClaim: (apt: number, claim: number, down: boolean) =>
    f(`/api/apartment/apartments/${apt}/claims/${claim}/down`, { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ down }) })
      .then(j<AptClaim>),
  undoAptClaim: (apt: number, claim: number) =>
    f(`/api/apartment/apartments/${apt}/claims/${claim}`, { method: "DELETE" }).then(j<AptBoard>),
  aptShopping: (apt: number, all = false) =>
    f(`/api/apartment/apartments/${apt}/shopping${all ? "?all=true" : ""}`).then(j<AptShopList>),
  addAptShopping: (apt: number, name: string) =>
    f(`/api/apartment/apartments/${apt}/shopping`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ name }) })
      .then(j<AptShopList>),
  setAptBought: (apt: number, ids: number[], bought: boolean) =>
    f(`/api/apartment/apartments/${apt}/shopping/bought`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ ids, bought }) })
      .then(j<AptShopList>),
  deleteAptShopping: (apt: number, id: number) =>
    f(`/api/apartment/apartments/${apt}/shopping/${id}`, { method: "DELETE" }).then(j<AptShopList>),
  aptExpenses: (apt: number, all = false) =>
    f(`/api/apartment/apartments/${apt}/expenses${all ? "?all=true" : ""}`).then(j<AptExpenseList>),
  addAptExpense: (apt: number, body: AptExpenseBody) =>
    f(`/api/apartment/apartments/${apt}/expenses`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) })
      .then(j<AptExpenseList>),
  updateAptExpense: (apt: number, id: number, body: AptExpenseBody) =>
    f(`/api/apartment/apartments/${apt}/expenses/${id}`, { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify(body) })
      .then(j<AptExpenseList>),
  setAptPaidBack: (apt: number, ids: number[], paid: boolean) =>
    f(`/api/apartment/apartments/${apt}/expenses/paid`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ ids, paid }) })
      .then(j<AptExpenseList>),
  deleteAptExpense: (apt: number, id: number) =>
    f(`/api/apartment/apartments/${apt}/expenses/${id}`, { method: "DELETE" }).then(j<AptExpenseList>),
  calendarSharingUsers: () => f("/api/calendar/calendars/sharing/users").then(j<string[]>),
  setCalendarSharing: (id: number, people: Record<string, string>) =>
    f(`/api/calendar/calendars/${id}/sharing`, { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ people }) })
      .then(j<Calendar[]>),
  deleteCalendar: (id: number) =>
    f(`/api/calendar/calendars/${id}`, { method: "DELETE" }).then(j<Calendar[]>),

  // Every calendar mutation replies with the full month snapshot for the
  // affected event's month (create/patch: its date; delete: its old date).
  // aheadDays reaches into the next month (the alarm watcher: an alarm a day
  // ahead of an event on the 1st rings the month before).
  calendarMonth: (month: string, aheadDays = 0) =>
    f("/api/calendar/events?" + new URLSearchParams({ month, ...(aheadDays ? { ahead_days: String(aheadDays) } : {}) }))
      .then(j<MonthEvents>),
  createEvent: (body: EventInput) =>
    f("/api/calendar/events", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) }).then(j<MonthEvents>),
  patchEvent: (id: number, body: Partial<EventInput>) =>
    f(`/api/calendar/events/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(body) }).then(j<MonthEvents>),
  // `occurrence` ("delete this event", only meaningful for a recurring
  // series) suppresses just that one date; omitted, it deletes the series.
  deleteEvent: (id: number, occurrence?: string) =>
    f(
      `/api/calendar/events/${id}` + (occurrence ? "?" + new URLSearchParams({ occurrence }) : ""),
      { method: "DELETE" },
    ).then(j<MonthEvents>),

  // ── controls (CC) — thin proxy to the CyanControls RoomServer services ──
  controlInfo: () => f("/api/controls/info").then(j<ControlsInfo>),
  assistantAudio: (audio: Blob, lang: string) =>
    f("/api/assistant/audio" + (lang ? `?lang=${lang}` : ""), { method: "POST", headers: { "content-type": audio.type }, body: audio }).then((r) => j(r)),
  assistantText: (text: string) =>
    f("/api/assistant/text", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ text }) }).then((r) => j(r)),
  assistantDecide: (id: string, confirm: boolean) =>
    f(`/api/assistant/changes/${id}`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ confirm }) }).then((r) => j(r)),
  assistantNew: () => f("/api/assistant", { method: "DELETE" }).then((r) => j(r)),
  sensorHistory: (device: string, route: string) =>
    f(`/api/controls/sensors/history?${new URLSearchParams({ device, route })}`).then(j<SensorHistory>),
  controlRoom: (topic: string, command: string, extra?: Record<string, unknown>) =>
    f(`/api/controls/room/${topic}`, {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ command, ...extra }),
    }).then(j<ControlsInfo>),
  controlFn: (name: string, body?: Record<string, unknown>) =>
    f(
      `/api/controls/fn/${name}`,
      body
        ? { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) }
        : { method: "POST" },
    ).then(j<ControlsInfo>),
  /** Voice names currently available on CyanManager (its `voices/` sub-folders). */
  controlVoices: () => f("/api/controls/voices").then(j<string[]>),
  controlPlayVoice: (name: string) =>
    f(`/api/controls/voices/${encodeURIComponent(name)}`, { method: "POST" }).then(j<unknown>),

  // ── movies — see api/services/movies.py. `id` is already percent-encoded
  // server-side; URLSearchParams encodes it a second time, which Starlette
  // undoes on the way in, so the backend still receives exactly that id.
  movies: (refresh = false) =>
    f("/api/movies/list" + (refresh ? "?refresh=true" : "")).then(j<MovieItem[]>),
  movieInfo: (id: string) =>
    f("/api/movies/info?" + new URLSearchParams({ id })).then(j<MovieInfo>),
  /** Where an Original-quality stream asked to start at `t` really starts —
   *  the keyframe before it (api/services/movies.py `keyframe_at`). */
  movieKeyframe: (id: string, t: number) =>
    f("/api/movies/keyframe?" + new URLSearchParams({ id, t: t.toFixed(3) }))
      .then(j<{ t: number }>).then((r) => r.t),
  deleteMovieSubtitle: (id: string, sub: string) =>
    f("/api/movies/subtitles?" + new URLSearchParams({ id, sub }), {
      method: "DELETE",
    }).then(j<MovieInfo>),

  /** Fire-and-forget teardown of a client's transcode. `keepalive` so it
   *  still goes out from a page that is being unloaded. */
  movieStop: (sid: string) =>
    fetch("/api/movies/stop?" + new URLSearchParams({ sid }), {
      method: "POST",
      keepalive: true,
    }).catch(() => {}),

  // ── movie preparation (staging folders) ────────────────────────────
  prepAreas: () => f("/api/prep/areas").then(j<{ areas: StagingArea[]; sources: MovieSource[]; tmdb: boolean; languages: { code: string; name: string }[]; extract_to: string | null }>),
  prepAccess: (area: string, path: string) =>
    f("/api/prep/access?" + new URLSearchParams({ area, path }))
      .then(j<{ path: string; rule: AccessRule; access: FolderAccess; users: string[] }>),
  prepSetAccess: (area: string, path: string, visibility: AccessMode | null, people: AccessRule["people"]) =>
    f("/api/prep/access?" + new URLSearchParams({ area, path }), {
      method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ visibility, people }),
    }).then(j<FolderAccess>),
  prepFiles: (area: string) =>
    f("/api/prep/files?" + new URLSearchParams({ area })).then(j<{ files: StagedFile[] }>),
  prepScan: (area: string) =>
    f("/api/prep/scan?" + new URLSearchParams({ area })).then(j<{ films: PrepPlan[] }>),
  prepText: (area: string, path: string) =>
    f("/api/prep/text?" + new URLSearchParams({ area, path }))
      .then(j<{ name: string; size: number; encoding: string; text: string }>),
  prepInfo: (area: string, path: string) =>
    f("/api/prep/info?" + new URLSearchParams({ area, path })).then(j<Record<string, any>>),
  /** `download`: save it rather than open it (Documents). */
  prepRawUrl: (area: string, path: string, download = false) =>
    "/api/prep/raw?" + new URLSearchParams({ area, path, ...(download ? { download: "true" } : {}) }),
  /** A picture scaled down to about `width` pixels, for galleries. `version`
   *  (the file's time) makes a changed picture a new URL. */
  prepThumbUrl: (area: string, path: string, width: number, version: number | string) =>
    "/api/prep/thumb?" + new URLSearchParams({ area, path, w: String(width), v: String(version) }),
  /** Make `jpeg` the thumbnail of a video (its owner only); null goes back
   *  to the video's first frame. */
  prepSetPoster: (area: string, path: string, jpeg: Blob | null) =>
    f("/api/prep/poster?" + new URLSearchParams({ area, path }),
      { method: "PUT", body: jpeg ?? "", headers: { "Content-Type": "image/jpeg" } })
      .then(j<{ poster: string | null }>),
  /** Make `path` -- a picture (its middle square, or the one at `at`), a
   *  video (its thumbnail, or `frame`: a JPEG of the one on screen), or a
   *  folder with an icon -- the icon of
   *  `folder` (by default the one `path` is in): .dir_info.ico, with
   *  .directory and desktop.ini pointing at it. Whoever manages `folder`. */
  prepSetFolderIcon: (area: string, path: string, folder?: string, at?: { x: number; y: number }, frame?: Blob) =>
    f("/api/prep/folder-icon?" + new URLSearchParams({
      area, path, ...(folder !== undefined ? { folder } : {}),
      ...(at ? { x: at.x.toFixed(4), y: at.y.toFixed(4) } : {}),
    }), { method: "PUT", ...(frame ? { body: frame, headers: { "Content-Type": "image/jpeg" } } : {}) })
      .then(j<{ folder: string; icon: number }>),
  prepIdentify: (title: string, year: string) =>
    f("/api/prep/identify?" + new URLSearchParams({ title, year }))
      .then(j<{ confident: boolean; match: TmdbCandidate | null; candidates: TmdbCandidate[] }>),
  /** Move a film's folder to another configured folder — a staging inbox,
   *  a staging output, or the library itself. Needs the `publish` permission. */
  prepMove: (id: string, to: string) =>
    f("/api/prep/move?" + new URLSearchParams({ id, to }), { method: "POST" })
      .then(j<{ moved: string; to: string; size: number }>),
  /** Rename one file or folder where it sits. Inside the real libraries this
   *  needs the `publish` permission; a staging folder is open. */
  prepRename: (area: string, path: string, name: string) =>
    f("/api/prep/rename?" + new URLSearchParams({ area, path, name }), { method: "POST" })
      .then(j<{ renamed: boolean; new_path: string; name: string; is_dir: boolean }>),
  // ── music staging — api/routers/music.py
  musicIdentify: (area: string, path: string, artist?: string, title?: string) =>
    f("/api/music/identify?" + new URLSearchParams({
      area, path,
      ...(artist !== undefined ? { artist } : {}),
      ...(title !== undefined ? { title } : {}),
    })).then(j<MusicIdentity>),
  musicFile: (area: string, path: string, choice: MusicOption) =>
    f("/api/music/file?" + new URLSearchParams({ area, path }), {
      method: "POST", headers: JSON_HEADERS, body: JSON.stringify(choice),
    }).then(j<{ path: string; new_path: string; tagged: boolean; cover: boolean }>),
  musicLibrary: () => f("/api/music/library").then(j<MusicLibrary>),
  /** An album's cover — with `width`, a copy about that many pixels wide. */
  musicArtUrl: (folder: string, width?: number) =>
    "/api/music/art?" + new URLSearchParams(width ? { folder, w: String(width) } : { folder }),
  musicAuto: (area: string) =>
    f("/api/music/auto?" + new URLSearchParams({ area })).then(j<MusicAuto>),
  musicCoverUrl: (releaseGroupId: string) =>
    "/api/music/cover?" + new URLSearchParams({ rg: releaseGroupId }),

  // ── encrypted folders of Documents (VAULT.md, ./vault.ts)
  prepVault: (path: string) =>
    f("/api/prep/vault?" + new URLSearchParams({ path })).then(j<VaultFile>),
  prepMakeVault: (parent: string, name: string, file: VaultFile) =>
    f("/api/prep/vault?" + new URLSearchParams({ path: parent, name }), {
      method: "POST", headers: JSON_HEADERS, body: JSON.stringify(file),
    }).then(j<{ new_path: string; name: string }>),
  prepSetVault: (path: string, file: VaultFile) =>
    f("/api/prep/vault?" + new URLSearchParams({ path }), {
      method: "PUT", headers: JSON_HEADERS, body: JSON.stringify(file),
    }).then(j<unknown>),
  /** A file's bytes as stored -- in a vault, still encrypted. */
  prepBytes: (area: string, path: string) =>
    f("/api/prep/raw?" + new URLSearchParams({ area, path, download: "true" })).then(bytesOf),

  /** Earth sync's "keep on phone" rules (api/routers/phone_sync.py), by
   *  the Documents tab's paths: a folder follows its own or the nearest
   *  above; with none it is not on the phone. */
  phoneRules: () => f("/api/phone-sync").then(j<{ paths: Record<string, boolean> }>),
  phoneKeep: (path: string, keep: boolean) =>
    f("/api/phone-sync", { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ path, keep }) })
      .then(j<{ paths: Record<string, boolean> }>),

  /** The folders of Images or Documents this user may see, each with what
   *  they may do there -- the phone's "Send to CyanHouse" picker. */
  prepFolders: (area: string) =>
    f("/api/prep/folders?" + new URLSearchParams({ area })).then(j<PrepFolders>),
  /** Create an empty folder inside `path` ("" being the area's root). */
  prepMkdir: (area: string, path: string, name: string) =>
    f("/api/prep/mkdir?" + new URLSearchParams({ area, path, name }), { method: "POST" })
      .then(j<{ new_path: string; name: string }>),
  /** Move a file or folder into another folder — the tree's drag and drop.
   *  `to` is the destination *folder*, "" being that area's root. */
  prepMovePath: (area: string, path: string, toArea: string, to: string) =>
    f("/api/prep/movepath?" + new URLSearchParams({ area, path, to_area: toArea, to }),
      { method: "POST" })
      .then(j<{
        moved: string; new_path: string; to_area: string; is_dir: boolean;
        /** Merged into a folder of the same name that was already there. */
        merged: boolean;
        /** Small files identical to one already there, dropped not moved. */
        identical: number;
        /** Files the destination already had, so not moved: for a person. */
        conflicts: MoveConflict[];
      }>),
  /** Settle one conflict: replace the file that was there, or keep both. */
  prepResolve: (area: string, path: string, toArea: string, dest: string,
                action: "replace" | "keep", upto: string) =>
    f("/api/prep/resolve?" + new URLSearchParams({ area, path, to_area: toArea, dest, action, upto }),
      { method: "POST" }).then(j<{ path: string; new_path: string }>),
  /** Remove a file, or a folder and everything under it. Not an unlink: it
   *  moves to that area's `.trash`, which the listing hides. */
  prepDelete: (area: string, path: string) =>
    f("/api/prep/delete?" + new URLSearchParams({ area, path }), { method: "POST" })
      .then(j<{ removed: string; is_dir: boolean; files: number; size: number; trash?: string; bin?: boolean }>),
  /** A bin, by what it holds: Documents' (api/routers/doc_bin.py) or
   *  Images' (api/routers/images_bin.py) -- what was deleted, by batch. */
  docBin: (kind: BinKind = "documents") => f(BIN_BASE[kind]).then(j<DocBin>),
  /** Puts one item of a batch (or all of it) back where it was. */
  docBinRestore: (id: string, path?: string, kind: BinKind = "documents") =>
    f(BIN_BASE[kind] + "/restore", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id, path: path ?? null }) }).then(j<{ restored: { path: string; to: string }[] }>),
  /** One item of a batch (or all of it), deleted for good. */
  docBinDelete: (id: string, path?: string, kind: BinKind = "documents") =>
    f(BIN_BASE[kind] + "/delete", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id, path: path ?? null }) }).then(j<{ files: number; size: number }>),
  docBinEmpty: (kind: BinKind = "documents") =>
    f(BIN_BASE[kind] + "/empty", { method: "POST" }).then(j<{ files: number; size: number }>),
  /** The disk this folder sits on — what it is called, and how full. */
  prepSpace: (area: string) =>
    f("/api/prep/space?" + new URLSearchParams({ area }))
      .then(j<{ name: string; mount: string; path: string; total: number; free: number; used: number;
        /** Images and Documents: the user's own space, not the disk's. */
        quota?: boolean }>),
  /** Queue a film for remuxing, saving the plan it was queued with. Always
   *  accepted if the film *can* be remuxed; refused at once if it cannot. */
  prepExecute: (area: string, plan: PrepPlan) =>
    f("/api/prep/execute?" + new URLSearchParams({ area }), {
      method: "POST", headers: JSON_HEADERS, body: JSON.stringify(plan),
    }).then(j<RemuxJob>),
  /** Queue every film in an inbox that is ready; the rest come back with
   *  the reason each is not. */
  prepRemuxAll: (area: string) =>
    f("/api/prep/remux_all?" + new URLSearchParams({ area }), { method: "POST" })
      .then(j<{ queued: RemuxJob[]; skipped: { folder: string; reason: string }[] }>),
  /** Queue the FLAC files among `paths` for conversion to MP3, each MP3
   *  replacing its FLAC — one job in the same queue as the remuxes. */
  prepConvertMp3: (area: string, paths: string[]) =>
    f("/api/prep/convert_mp3?" + new URLSearchParams({ area }), {
      method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ paths }),
    }).then(j<{ queued: RemuxJob[]; skipped: { folder: string; reason: string }[] }>),
  /** Queue the picked videos to have every audio and subtitle track copied
   *  out into the extraction folder — one job in the same queue. */
  prepExtractTracks: (area: string, paths: string[]) =>
    f("/api/prep/extract_tracks?" + new URLSearchParams({ area }), {
      method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ paths }),
    }).then(j<{ queued: RemuxJob[]; skipped: { folder: string; reason: string }[] }>),
  /** Save the picked files and folders: one file as it is, more as one
   *  ZIP. A form post, so the browser's own download takes it — the page
   *  stays where it is and holds none of it. */
  prepDownload: (area: string, paths: string[], onError: (message: string) => void) => {
    // Into a hidden frame, so a refusal does not replace the page: a
    // download never loads anything there, so a load is the error's body.
    const frame = document.createElement("iframe");
    frame.name = "dl-" + Math.random().toString(36).slice(2);
    frame.hidden = true;
    frame.onload = () => {
      let text = "";
      try { text = frame.contentDocument?.body?.innerText ?? ""; } catch { /* not ours */ }
      let message = text;
      try { message = JSON.parse(text).detail ?? text; } catch { /* plain text */ }
      onError(message.trim()
        ? translate("srv_ui_download_failed_detail", { message: serverText(message) })
        : translate("srv_ui_download_failed"));
      frame.remove();
    };
    document.body.appendChild(frame);
    // A download leaves the frame empty for good; it is cleared after a while.
    window.setTimeout(() => frame.remove(), 10 * 60 * 1000);
    const form = document.createElement("form");
    form.method = "POST";
    form.action = "/api/prep/download";
    form.target = frame.name;
    form.hidden = true;
    for (const [name, value] of [["area", area], ["paths", JSON.stringify(paths)]]) {
      const input = document.createElement("input");
      input.type = "hidden"; input.name = name; input.value = value;
      form.appendChild(input);
    }
    document.body.appendChild(form);
    form.submit();
    form.remove();
  },
  /** The queue: running first, then waiting in order, then finished. */
  prepJobs: () => f("/api/prep/jobs").then(j<{ jobs: RemuxJob[] }>),
  /** Drop a queued remux, stop a running one, or clear a finished one. */
  prepRemoveJob: (id: string) =>
    f(`/api/prep/jobs/${encodeURIComponent(id)}`, { method: "DELETE" }).then(j<RemuxJob>),
  prepClearJobs: () => f("/api/prep/jobs/clear", { method: "POST" }).then(j<{ jobs: RemuxJob[] }>),
  /** Remember what was decided about a film — sent on every change, so the
   *  server always has the latest, and a queued remux uses it. */
  prepSavePlan: (area: string, plan: PrepPlan) =>
    f("/api/prep/plan?" + new URLSearchParams({ area }), {
      method: "PUT", headers: JSON_HEADERS, body: JSON.stringify(plan),
    }).then(j<{ fingerprint: string; conflicts: string[] }>),

  // Every diary mutation replies with the full month snapshot for `month`.
  columns: () => f("/api/personal/columns").then(j<Column[]>),
  addColumn: (body: Partial<Column>, month: string) =>
    f(`/api/personal/columns?month=${month}`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) }).then(j<MonthData>),
  patchColumn: (key: string, body: Partial<Column>, month: string) =>
    f(`/api/personal/columns/${key}?month=${month}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(body) }).then(j<MonthData>),
  deleteColumn: (key: string, month: string) =>
    f(`/api/personal/columns/${key}?month=${month}`, { method: "DELETE" }).then(j<MonthData>),
  reorderColumns: (keys: string[], month: string) =>
    f(`/api/personal/columns/order?month=${month}`, { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ keys }) }).then(j<MonthData>),

  units: () => f("/api/personal/units").then(j<string[]>),
  addUnit: (unit: string, month: string) =>
    f(`/api/personal/units?month=${month}`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ unit }) }).then(j<MonthData>),
  deleteUnit: (unit: string, month: string) =>
    f(`/api/personal/units?unit=${encodeURIComponent(unit)}&month=${month}`, { method: "DELETE" }).then(j<MonthData>),

  month: (month: string) => f(`/api/personal/entries?month=${month}`).then(j<MonthData>),
  putDay: (date: string, values: Record<string, unknown>) =>
    f(`/api/personal/entries/${date}`, { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ values }) }).then(j<MonthData>),
};

/** Follow a held endpoint (api/longpoll.py on the server): ask with the tag
 *  of what we have, get an answer when it changes (or after `wait` seconds
 *  anyway), ask again. `onValue` hears every answer. Stops when `signal`
 *  aborts; after a failure it waits a little before asking again. */
export function follow<T>(
  url: string,
  onValue: (v: T) => void,
  signal: AbortSignal,
  wait = 25,
  onError?: () => void,
): void {
  let since = "";
  const sleep = (ms: number) => new Promise<void>((r) => {
    const t = window.setTimeout(r, ms);
    signal.addEventListener("abort", () => { window.clearTimeout(t); r(); }, { once: true });
  });
  (async () => {
    while (!signal.aborted) {
      try {
        const sep = url.includes("?") ? "&" : "?";
        const r = await f(`${url}${sep}${new URLSearchParams({ since, wait: String(wait) })}`, { signal });
        const v = await j<T>(r);
        since = r.headers.get("X-Tag") ?? "";
        if (!signal.aborted) onValue(v);
        // An answer without a tag (an older server) would come back at once
        // every time: pace it like the old poll instead.
        if (!since) await sleep(1000);
      } catch {
        if (signal.aborted) break;
        onError?.();
        // Asked again without a tag, so the server answers at once.
        since = "";
        await sleep(3000);
      }
    }
  })();
}

/** The version counters, followed once for the whole page however many
 *  panels want them: the first to subscribe starts the one held request,
 *  the last to leave stops it. Each panel picks the counters it cares about
 *  and refetches when those move. */
const versionStore = {
  value: { diary: 0, weather: 0, food: 0, forecast: 0, calendar: 0, prep: 0, stocks: 0, finance: 0, balances: 0 } as Versions,
  listeners: new Set<(v: Versions) => void>(),
  stop: null as AbortController | null,
};

function subscribeVersions(listener: (v: Versions) => void): () => void {
  versionStore.listeners.add(listener);
  if (!versionStore.stop) {
    const stop = new AbortController();
    versionStore.stop = stop;
    follow<Versions>("/api/version", (next) => {
      const cur = versionStore.value;
      if ((Object.keys(next) as (keyof Versions)[]).some((k) => next[k] !== cur[k])) {
        versionStore.value = next;
        versionStore.listeners.forEach((l) => l(next));
      }
    }, stop.signal);
  }
  return () => {
    versionStore.listeners.delete(listener);
    if (!versionStore.listeners.size && versionStore.stop) {
      versionStore.stop.abort();
      versionStore.stop = null;
    }
  };
}

/** The counters, kept current: see versionStore. Only the ones named make
 *  the caller re-render (the stocks' counter, say, moves with every trade
 *  the recorder saves -- no reason to redraw Finance's charts). */
export function useVersionPoll(...keys: (keyof Versions)[]): Versions {
  const [v, setV] = useState<Versions>(versionStore.value);
  useEffect(() => {
    const take = (next: Versions) => setV((prev) => (keys.some((k) => prev[k] !== next[k]) ? next : prev));
    take(versionStore.value);
    return subscribeVersions(take);
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  return v;
}

/** One-shot fetch (not polled -- permissions are static for the life of a
 *  session, only changing via a backend restart): what the current user is
 *  allowed to see, fetched once at app start so panels can be hidden and
 *  their APIs never called in the first place, rather than every panel
 *  discovering it's restricted from its own first request 403ing. `loaded`
 *  is false until that first reply lands (or fails); callers should hold
 *  off rendering/mounting any panel content until then, since `visible` is
 *  meaningless -- neither "restricted" nor "unrestricted" -- before that. */
/** Whether a visibility list (null: everything) lets this user see a panel
 *  or one of its tabs -- the ids of api/auth.py's TABS. */
export function sees(visible: string[] | null, id: string): boolean {
  return visible === null || visible.includes(id);
}

/** Everyone's pictures by name (Avatar.tsx), asked again whenever the users
 *  change (useVisibility) or one is set here. */
let avatars: Record<string, string> = {};
const avatarSubs = new Set<() => void>();
export function refreshAvatars(): void {
  api.avatars().then((m) => { avatars = m; avatarSubs.forEach((f) => f()); }, () => {});
}
export function useAvatars(): Record<string, string> {
  return useSyncExternalStore((f) => { avatarSubs.add(f); return () => avatarSubs.delete(f); }, () => avatars);
}

export function useVisibility(): {
  visible: string[] | null;
  loaded: boolean;
  permissions: Record<string, boolean>;
  avatar: string | null;
} {
  const [visible, setVisible] = useState<string[] | null>(null);
  const [avatar, setAvatar] = useState<string | null>(null);
  const [permissions, setPermissions] = useState<Record<string, boolean>>({});
  const [loaded, setLoaded] = useState(false);
  // Asked again whenever the users change (an admin gave or took a tab).
  const { users } = useVersionPoll("users");

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    const attempt = () => {
      api.me()
        .then((me) => {
          if (!alive) return;
          setVisible(me.visible_panels);
          setPermissions(me.permissions || {});
          setAvatar(me.avatar ?? null);
          // Everyone's pictures, with the users' version as /api/me.
          refreshAvatars();
          setLoaded(true);
          // The Android shell's background work follows the tabs too: no
          // calendar tab, no alarm watching (AlarmService.kt).
          sendNative("panels", { visible: me.visible_panels });
        })
        .catch(() => {
          // Transient (server not up yet, brief network blip) -- retry
          // rather than leaving the app stuck on its loading state forever.
          if (alive) timer = window.setTimeout(attempt, 2000);
        });
    };
    attempt();
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [users]);

  return { visible, loaded, permissions, avatar };
}
