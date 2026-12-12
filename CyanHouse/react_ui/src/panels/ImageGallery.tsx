import type React from "react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useBackToClose } from "../backClose";
import { ACCESS_RANK, api, FolderAccess, StagedFile } from "../api";
import { AccessBadge } from "./ShareDialog";
import { useT } from "../i18n";
import { Icon, IconName } from "./icons";
import { usePhone } from "../narrow";
import { useMediaActions } from "./mediaActions";

/** Tiles drawn at a time: a first screenful or two, then another batch
 *  whenever the end of what is drawn comes near — so ten thousand photos
 *  do not mean ten thousand tiles on the page at once. */
const BATCH = 150;
const GAP = 8;
/** A picture whose size the server does not know yet is laid out as this. */
const UNKNOWN_RATIO = 1.5;

/** `full`: the row spans the width (its tiles share out the last pixel of
 *  rounding); the last row of a folder does not, and keeps its tiles' sizes. */
type Row = { items: { file: StagedFile; index: number; w: number }[]; h: number; full: boolean };

/** Justified rows: pictures fill a row, left to right, until it is as wide
 *  as `width` at about `target` height; the row is then scaled to fit that
 *  width exactly. The last row keeps the target height rather than being
 *  stretched — unless `complete` is false (the folder is only partly drawn),
 *  when it is left out, so it does not change shape as more arrive. */
function justify(list: StagedFile[], width: number, target: number, complete: boolean): Row[] {
  const rows: Row[] = [];
  let cur: { file: StagedFile; index: number; r: number }[] = [];
  let sum = 0;
  const ratio = (f: StagedFile) => (f.width && f.height ? f.width / f.height : UNKNOWN_RATIO);
  list.forEach((file, index) => {
    const r = ratio(file);
    cur.push({ file, index, r });
    sum += r;
    const gaps = GAP * (cur.length - 1);
    if (sum * target + gaps >= width) {
      const h = (width - gaps) / sum;
      rows.push({ h, full: true, items: cur.map((c) => ({ file: c.file, index: c.index, w: c.r * h })) });
      cur = [];
      sum = 0;
    }
  });
  if (cur.length && complete) {
    rows.push({ h: target, full: false, items: cur.map((c) => ({ file: c.file, index: c.index, w: c.r * target })) });
  }
  return rows;
}

/** A folder shown as a card on the gallery's first layer: every picture
 *  under it (its subfolders' too), and the one on its cover. */
/** `count` is its pictures, `videos` its videos and `audios` its sound
 *  files, each counted apart. */
/** `others` (Documents only): the files that are none of those. */
type Album = { path: string; name: string; count: number; videos: number; audios: number; others: number; albums: number; cover: StagedFile | null; depth: number };

const byName = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });
/** Pictures: the most recently modified first, name order among equals. */
export const byDate = (a: StagedFile, b: StagedFile) => b.modified - a.modified || byName(a.name, b.name);

/** The Images tab's default view. First the folders, as cards with a
 *  picture on the cover — ten thousand photos are not all put on one page —
 *  and inside one, its own subfolders the same way and then its pictures,
 *  in justified rows: left to right, the most recently modified first, every picture of a row
 *  the same height and the row as wide as the page, none of them cropped.
 *  The rows are worked out from the pictures' sizes (the server knows them
 *  before any thumbnail loads), so nothing moves as they load, and loading
 *  more only adds rows underneath. A search looks through everything under
 *  the open folder and shows what matches folder by folder.
 *  A click opens the picture full screen (ImageViewer), where the arrows
 *  walk through the folder it was opened from.
 *
 *  The thumbnails are small copies made by the server (api/services/
 *  thumbs.py); the viewer shows the picture itself. Photos dropped on a
 *  folder's card, or on the open folder, from the computer are added to it;
 *  moving and renaming them is the Folders view's job. */
export function ImageGallery({ area, files, loading, query, size, folder: at, onFolder, onOpen, onUpload, onShare, onMove, onRemove, onRenameFolder, onUploadFiles, onBin, onFolderIcon, docs }: {
  area: string;
  files: StagedFile[];
  /** The listing has not arrived yet. */
  loading?: boolean;
  query: string;
  /** Row height and card width in pixels (the size slider). */
  size: number;
  /** The folder open ("" is the top), and a way to open another. */
  folder: string;
  onFolder: (folder: string) => void;
  onOpen: (list: StagedFile[], index: number) => void;
  /** Put what was dropped into `folder` ("" is the top) — it may hold
   *  whole folders. Absent for someone who may not. */
  onUpload?: (from: DataTransfer, folder: string) => void;
  /** Open an album's sharing — offered on the badge of albums this user
   *  may change (their own; for an admin, the ones nobody owns). */
  onShare?: (folder: string) => void;
  /** Move the picked pictures and folders into `to` ("" is the top), or
   *  delete them (to the library's trash). */
  onMove?: (paths: string[], to: string) => Promise<void>;
  onRemove?: (paths: string[]) => Promise<void>;
  /** Files picked with the menu's Upload, into `folder`. Absent for
   *  someone who may not upload here at all. */
  onUploadFiles?: (files: File[], folder: string) => void;
  /** The menu's Rename this folder: the folder's new path, or null. */
  onRenameFolder?: (path: string, name: string) => Promise<string | null>;
  /** The menu's Bin (Images'; Documents' comes in `docs`). */
  onBin?: () => void;
  /** The menu's Use as parent folder's icon: make `source` (a picture, or
   *  a folder with an icon) the icon of `folder`. */
  onFolderIcon?: (source: string, folder: string) => Promise<void>;
  /** The Documents tab: every file, not only pictures -- the others as tiles
   *  with their type, opened by `onOpenFile` (as is an encrypted folder,
   *  a card with a padlock: the server cannot read it, so it has no cover).
   *  The path bar is there at the top too, named `rootLabel`. */
  docs?: {
    rootLabel: string;
    onOpenFile: (f: StagedFile) => void;
    /** Files dropped from the computer on an encrypted folder's card. */
    onDropOnVault?: (vault: StagedFile, dt: DataTransfer) => void;
    /** The menu's New encrypted folder, inside `folder`. */
    onNewVault?: (folder: string) => void;
    /** The folder that is the top here (this user's own), "" none: the path
     *  bar starts below it, and nothing goes above it. */
    home?: string;
    /** The menu's Bin: what was deleted (BinDialog). */
    onBin?: () => void;
  };
}) {
  const { t } = useT();
  const phone = usePhone();
  const q = query.trim().toLowerCase();
  // What is laid out as a file: in Documents everything but folders.
  const vis = (f: StagedFile) => (docs ? f.kind !== "folder" && f.kind !== "vault" : shown(f));
  // What a drag of files is over: a folder's card ("a:" + folder), a
  // section ("s:" + folder), or the space around them ("bg"). Kept apart
  // because the top folder's name is "" too, and dropping on one must not
  // light up everything.
  const [dropOn, setDropOn] = useState<string | null>(null);
  // Documents: which folders the phone keeps (api/routers/phone_sync.py):
  // a folder's own rule or the nearest above, up to the user's folder
  // itself (its rule is also the loose files'); none, not on the phone.
  const [phoneRules, setPhoneRules] = useState<Record<string, boolean> | null>(null);
  useEffect(() => {
    if (!docs) return;
    api.phoneRules().then((r) => setPhoneRules(r.paths)).catch(() => setPhoneRules(null));
  }, [!!docs, files]);
  const onPhone = (path: string) => {
    if (!phoneRules) return false;
    const parts = path.split("/");
    for (let i = parts.length; i > 0; i--) {
      const rule = phoneRules[parts.slice(0, i).join("/")];
      if (rule !== undefined) return rule;
    }
    return false;
  };
  const setKeep = (path: string, keep: boolean) =>
    api.phoneKeep(path, keep).then((r) => setPhoneRules(r.paths)).catch((e) => window.alert(String(e)));
  // Each folder's access, from the listing (the server attaches it).
  // Inside this user's own folder of Images (its top folder is theirs).
  const ownTop = (path: string) => !!accessOf.get(path.split("/")[0])?.can_share;
  const accessOf = useMemo(() => {
    const m = new Map<string, FolderAccess>();
    for (const f of files) if (f.kind === "folder" && f.access) m.set(f.path, f.access);
    return m;
  }, [files]);
  // Folders with an icon of their own (its time): their card shows it
  // rather than a picture from inside.
  const iconOf = useMemo(() => {
    const m = new Map<string, number>();
    for (const f of files) if (f.kind === "folder" && f.icon) m.set(f.path, f.icon);
    return m;
  }, [files]);
  // What the open folder's card shows, for the menu's Use as parent
  // folder's icon: its own icon, or the picture or video on its cover (as
  // albums pick it: the first of the shallowest folder in it).
  const hereCover = useMemo(() => {
    if (!at) return null;
    if (iconOf.has(at)) return at;
    let best: StagedFile | null = null, bestDepth = Infinity;
    for (const f of files) {
      if (!(f.kind === "image" || isVideo(f)) || !(f.folder === at || f.folder.startsWith(at + "/"))) continue;
      const depth = f.folder === at ? 0 : f.folder.slice(at.length + 1).split("/").length;
      if (depth < bestDepth || (depth === bestDepth && best && byName(f.path, best.path) < 0)) { best = f; bestDepth = depth; }
    }
    return best?.path ?? null;
  }, [files, at, iconOf]);
  const mayAdd = (folder: string) => {
    // The top holds only each user's folder: nothing is added there.
    if (!folder) return false;
    const a = accessOf.get(folder);
    return !!a && ACCESS_RANK[a.level] >= ACCESS_RANK.add;
  };
  // What this user may move or delete: whatever sits in a folder they
  // manage (a folder by its own access), or a loose file at the top that
  // they put there (it carries its own).
  const pickable = useMemo(() => {
    const manages = (folder: string) => {
      const a = accessOf.get(folder);
      return !!a && ACCESS_RANK[a.level] >= ACCESS_RANK.manage;
    };
    const m = new Set<string>();
    for (const f of files) {
      const ok = f.kind === "folder" ? manages(f.path) && !accessOf.get(f.path)?.home
        : f.access ? ACCESS_RANK[f.access.level] >= ACCESS_RANK.manage : manages(f.folder);
      if (ok) m.add(f.path);
    }
    return m;
  }, [files, accessOf]);
  // The picked pictures and folders. Picking starts from a tile's tick (or a
  // Ctrl-click); while anything is picked a click picks rather than opens,
  // and Shift picks everything between the last one and this one.
  const [sel, setSel] = useState<Set<string>>(() => new Set());
  const anchor = useRef<string | null>(null);
  const [moving, setMoving] = useState(false);
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);
  // Picking without a modifier key (a phone has none): the menu's Select
  // shows every tick, and a tap picks until the bar's ✕.
  const [selecting, setSelecting] = useState(false);
  const clearSel = () => { setSel(new Set()); anchor.current = null; setMoving(false); setArmed(false); setSelecting(false); };
  useEffect(clearSel, [at, q]);
  useEffect(() => { setArmed(false); }, [sel]);
  useEffect(() => {
    if (!sel.size) return;
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") clearSel(); };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [sel.size]);

  const dropProps = (folder: string, zone: string) => onUpload && mayAdd(folder) ? {
    onDragOver: (e: React.DragEvent) => {
      if (!e.dataTransfer.types.includes("Files")) return;
      e.preventDefault();
      e.stopPropagation();
      e.dataTransfer.dropEffect = "copy";
      setDropOn(zone);
    },
    onDragLeave: (e: React.DragEvent) => {
      if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDropOn((c) => (c === zone ? null : c));
    },
    onDrop: (e: React.DragEvent) => {
      if (!e.dataTransfer.types.includes("Files")) return;
      e.preventDefault();
      e.stopPropagation();
      setDropOn(null);
      onUpload(e.dataTransfer, folder);
    },
  } : {};

  const inside = (f: string) => at === "" || f === at || f.startsWith(at + "/");
  // The open folder's subfolders, as cards, and its own pictures.
  const [albums, direct, vaults] = useMemo(() => {
    const cards = new Map<string, Album>();
    const kids = new Map<string, Set<string>>();
    const own: StagedFile[] = [];
    const locked: StagedFile[] = [];
    for (const f of files) {
      if (f.kind === "vault" && f.folder === at) { locked.push(f); continue; }
      if (!vis(f) || !inside(f.folder)) continue;
      if (f.folder === at) { own.push(f); continue; }
      const rest = (at ? f.folder.slice(at.length + 1) : f.folder).split("/");
      const path = at ? `${at}/${rest[0]}` : rest[0];
      const depth = rest.length;
      const a = cards.get(path);
      const video = isVideo(f), audio = isAudio(f), other = !shown(f);
      // A sound file (or a document) has no picture to put on the cover.
      const flat = audio || other;
      if (!a) cards.set(path, { path, name: rest[0], count: video || flat ? 0 : 1, videos: video ? 1 : 0,
                                audios: audio ? 1 : 0, others: other ? 1 : 0, albums: 0,
                                cover: flat ? null : f, depth: flat ? 99 : depth });
      else {
        if (video) a.videos++; else if (audio) a.audios++; else if (other) a.others++; else a.count++;
        // The cover: the first picture of the shallowest folder in it.
        if (!flat && (!a.cover || depth < a.depth || (depth === a.depth && byName(f.path, a.cover.path) < 0))) {
          a.cover = f;
          a.depth = depth;
        }
      }
      if (rest.length > 1) {
        const k = kids.get(path) ?? new Set<string>();
        k.add(rest[1]);
        kids.set(path, k);
      }
    }
    // Folders with no pictures in them yet (a new album) are albums too.
    for (const f of files) {
      if (f.kind !== "folder" || !inside(f.path) || f.path === at) continue;
      const rest = (at ? f.path.slice(at.length + 1) : f.path).split("/");
      const path = at ? `${at}/${rest[0]}` : rest[0];
      if (!cards.has(path)) cards.set(path, { path, name: rest[0], count: 0, videos: 0, audios: 0, others: 0, albums: 0, cover: null, depth: 99 });
      if (rest.length > 1) {
        const k = kids.get(path) ?? new Set<string>();
        k.add(rest[1]);
        kids.set(path, k);
      }
    }
    for (const [path, k] of kids) cards.get(path)!.albums = k.size;
    // Documents: the files by name, as a folder lists them; pictures by date.
    own.sort(docs ? (a, b) => byName(a.name, b.name) : byDate);
    locked.sort((a, b) => byName(a.name, b.name));
    return [[...cards.values()].sort((a, b) => byName(a.name, b.name)), own, locked] as const;
  }, [files, at, !!docs]);

  // Searching: what matches under the open folder, folder by folder.
  const sections = useMemo(() => {
    if (!q) return direct.length ? [[at, direct] as [string, StagedFile[]]] : [];
    const by = new Map<string, StagedFile[]>();
    for (const f of files) {
      if (!vis(f) || !inside(f.folder)) continue;
      if (!f.path.toLowerCase().includes(q)) continue;
      const l = by.get(f.folder) ?? [];
      l.push(f);
      by.set(f.folder, l);
    }
    for (const l of by.values()) l.sort(docs ? (a, b) => byName(a.name, b.name) : byDate);
    // The open folder first, then the others by name.
    return [...by.entries()].sort(([a], [b]) => (a === at ? -1 : b === at ? 1 : byName(a, b)));
  }, [files, q, at, direct]);

  // Everything pickable in the order it is shown, for Shift ranges and
  // "all": the folder cards, then the pictures, section by section.
  const shownOrder = () => [
    ...(q ? [] : [...vaults, ...albums].map((a) => a.path)),
    ...sections.flatMap(([, list]) => list.map((f) => f.path)),
  ].filter((p) => pickable.has(p));
  const pick = (path: string, e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    const from = anchor.current;
    setSel((cur) => {
      const next = new Set(cur);
      if (e.shiftKey && from && from !== path) {
        const order = shownOrder();
        const i = order.indexOf(from), j = order.indexOf(path);
        if (i >= 0 && j >= 0) {
          for (const p of order.slice(Math.min(i, j), Math.max(i, j) + 1)) next.add(p);
          return next;
        }
      }
      if (next.has(path)) next.delete(path); else next.add(path);
      return next;
    });
    anchor.current = path;
  };
  /** A click on a tile or card: picks while picking (or with a modifier),
   *  otherwise does `open`. */
  // A long press (a phone's way in): selection mode, with what was pressed
  // picked. Found by the pressed element's data-path, so every kind of tile
  // and card gets it; the click the release makes is then swallowed.
  const press = useRef<{ timer: number; x: number; y: number } | null>(null);
  const swallowClick = useRef(false);
  const endPress = () => { if (press.current) { clearTimeout(press.current.timer); press.current = null; } };
  const longPress = {
    onPointerDown: (e: React.PointerEvent) => {
      if (e.pointerType !== "touch") return;
      // A new touch: a long press's leftover (some phones send no click
      // after one) must not eat this tap.
      swallowClick.current = false;
      const path = (e.target as HTMLElement).closest<HTMLElement>("[data-path]")?.dataset.path;
      endPress();
      if (!path || !pickable.has(path)) return;
      press.current = {
        x: e.clientX, y: e.clientY,
        timer: window.setTimeout(() => {
          press.current = null;
          swallowClick.current = true;
          setSelecting(true);
          anchor.current = path;
          setSel((cur) => new Set(cur).add(path));
          navigator.vibrate?.(15);
        }, 500),
      };
    },
    onPointerMove: (e: React.PointerEvent) => {
      const p = press.current;
      if (p && Math.hypot(e.clientX - p.x, e.clientY - p.y) > 10) endPress();
    },
    onPointerUp: endPress,
    onPointerCancel: endPress,
    // The phone's own long-press menu (save image, ...) stays away.
    onContextMenu: (e: React.MouseEvent) => { if (phone) e.preventDefault(); },
  };
  useEffect(() => endPress, []);
  const clickOr = (path: string, open: () => void) => (e: React.MouseEvent) => {
    if (swallowClick.current) { swallowClick.current = false; e.preventDefault(); return; }
    if (sel.size || selecting || e.ctrlKey || e.metaKey || e.shiftKey) {
      if (pickable.has(path)) pick(path, e);
      else e.preventDefault();
      return;
    }
    open();
  };
  // Where the picked things may go: any folder this user may add to, but
  // not into one of the picked folders, nor where they all already are.
  const destinations = useMemo(() => {
    if (!sel.size) return [];
    const picked = [...sel];
    const folders = new Set(files.filter((f) => f.kind === "folder").map((f) => f.path));
    const pickedFolders = picked.filter((p) => folders.has(p));
    const parents = new Set(picked.map((p) => (p.includes("/") ? p.slice(0, p.lastIndexOf("/")) : "")));
    return ["", ...folders].filter((p) => mayAdd(p)
      && !pickedFolders.some((f) => p === f || p.startsWith(f + "/"))
      && !(parents.size === 1 && parents.has(p)))
      .sort(byName);
  }, [sel, files, accessOf]);
  const run = async (what: () => Promise<void>) => {
    setBusy(true);
    try { await what(); clearSel(); } finally { setBusy(false); setArmed(false); setMoving(false); }
  };
  // A phone: the whole path bar, one row of finger-sized icons -- ✕ and the
  // count at the left; all, move and delete at the right.
  const selBar = (sel.size > 0 || selecting) && phone ? (
    <div className="ig-selbar ig-selbar-phone" onClick={(e) => e.stopPropagation()}>
      <button className="ghost ig-selbtn" disabled={busy} onClick={clearSel} title={t("ig_clear_sel")} aria-label={t("ig_clear_sel")}>
        <Icon name="close" size={18} className="" />
      </button>
      <span className="ig-selcount">{t("ig_selected", { n: sel.size })}</span>
      <button className="ghost ig-selbtn" disabled={busy} title={t("ig_select_all")} aria-label={t("ig_select_all")}
              onClick={() => setSel(new Set(shownOrder()))}>
        <Icon name="check" size={18} className="" />
      </button>
      {onMove && (
        <span className="ig-movewrap">
          <button className={"ghost ig-selbtn" + (moving ? " active" : "")} disabled={busy || !sel.size}
                  title={t("ig_move_to")} aria-label={t("ig_move_to")} onClick={() => setMoving((m) => !m)}>
            {busy && moving ? <span className="mv-ring" aria-hidden /> : <Icon name="moveTo" size={18} className="" />}
          </button>
          {moving && !busy && (
            <MovePicker folders={destinations} onClose={() => setMoving(false)}
                        onPick={(to) => run(() => onMove([...sel], to))} />
          )}
        </span>
      )}
      {onRemove && (
        <button className={"ghost ig-selbtn danger" + (armed ? " armed" : "")} disabled={busy || !sel.size}
                title={t("delete")} aria-label={t("delete")}
                onClick={() => { if (!armed) { setArmed(true); return; } run(() => onRemove([...sel])); }}>
          {busy && !moving ? <span className="mv-ring" aria-hidden />
            : <><Icon name="trash" size={18} className="" />{armed && <span>{t("ig_delete_n_short", { n: sel.size })}</span>}</>}
        </button>
      )}
    </div>
  ) : (sel.size > 0 || selecting) && (
    <div className="ig-selbar" onClick={(e) => e.stopPropagation()}>
      <span className="ig-selcount">{t("ig_selected", { n: sel.size })}</span>
      <button className="ghost" disabled={busy}
              onClick={() => setSel(new Set(shownOrder()))}>{t("ig_select_all")}</button>
      {onMove && (
        <span className="ig-movewrap">
          <button disabled={busy} onClick={() => setMoving((m) => !m)}>
            {busy && moving ? t("ig_moving") : t("ig_move_to")}
          </button>
          {moving && !busy && (
            <MovePicker folders={destinations} onClose={() => setMoving(false)}
                        onPick={(to) => run(() => onMove([...sel], to))} />
          )}
        </span>
      )}
      {onRemove && (
        <button className={"danger" + (armed ? " armed" : "")} disabled={busy}
                onClick={() => { if (!armed) { setArmed(true); return; } run(() => onRemove([...sel])); }}>
          {busy && !moving ? t("ig_deleting") : armed ? t("ig_delete_n_confirm", { n: sel.size }) : `🗑 ${t("delete")}`}
        </button>
      )}
      <button className="ghost" disabled={busy} onClick={clearSel} title={t("ig_clear_sel")}>✕</button>
    </div>
  );

  // The width the rows fill: the gallery's, less its padding.
  const box = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => {
      const cs = getComputedStyle(el);
      setWidth(Math.floor(el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight)));
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const dpr = Math.min(2, window.devicePixelRatio || 1);

  // Where each folder was scrolled to, so going back up lands where the
  // folder was left rather than at the top.
  const scrolled = useRef(new Map<string, number>());
  const go = (folder: string) => {
    if (box.current) scrolled.current.set(at, box.current.scrollTop);
    onFolder(folder);
  };
  useLayoutEffect(() => {
    if (box.current) box.current.scrollTop = scrolled.current.get(at) ?? 0;
  }, [at]);

  // How many tiles are drawn, over all the sections in order. Back to the
  // first batch when the search or the folder changes; a new photo
  // arriving does not.
  const [limit, setLimit] = useState(BATCH);
  useEffect(() => { setLimit(BATCH); }, [q, at]);
  const total = sections.reduce((n, [, list]) => n + list.length, 0);
  const more = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const el = more.current;
    if (!el || limit >= total) return;
    const io = new IntersectionObserver(
      (seen) => { if (seen.some((x) => x.isIntersecting)) setLimit((n) => n + BATCH); },
      { rootMargin: "1200px 0px" });
    io.observe(el);
    return () => io.disconnect();
  }, [limit, total, sections]);
  let budget = limit;
  const drawn = sections.map(([folder, list]) => {
    const take = Math.max(0, Math.min(list.length, budget));
    budget -= take;
    return [folder, list, take] as const;
  }).filter(([, , take]) => take > 0)
    .map(([folder, list, take]) => {
      // Pictures and videos in justified rows; sound files have no picture
      // to size a tile by, so they go in a list of their own underneath.
      // Documents' other files: tiles with their type, after both.
      const part = list.slice(0, take);
      const visual = part.filter((f) => shown(f) && !isAudio(f));
      return [folder, list, width > 0 ? justify(visual, width, size, take === list.length) : [],
              part.filter(isAudio), part.filter((f) => !shown(f))] as const;
    });

  const crumbs = at ? at.split("/") : [];
  // The path bar's part: below Documents' home folder, which is its top.
  const home = docs?.home ?? "";
  const inHome = !!home && (at === home || at.startsWith(home + "/"));
  const shownCrumbs = inHome ? crumbs.slice(home.split("/").length) : crumbs;
  const top = inHome ? home : "";
  const under = (parts: string[]) => [top, ...parts].filter(Boolean).join("/");
  // A new folder, here: offered where this user may add (image_access.py).
  // Not while the library is still being read: the card alone would look
  // like an empty library, until the albums appear around it.
  const canCreate = !q && !loading && !!onUpload && mayAdd(at);
  // The menu's New folder: its card, named in place, first among the folders.
  const [naming, setNaming] = useState(false);
  useEffect(() => { setNaming(false); }, [at, q]);
  const showAlbums = !q && (albums.length > 0 || vaults.length > 0 || (canCreate && naming));
  const rootLabel = docs ? docs.rootLabel : t("ig_pictures");
  const picturesFirst = !!at && !q;
  const albumsBlock = showAlbums && (
    <>
      {picturesFirst && sections.length > 0 && (
        <header className="ig-head ig-folderhead">
          <h3>{t("ig_folders")}</h3>
          <span className="ig-count">{albums.length + vaults.length}</span>
          <span className="ig-line" aria-hidden />
        </header>
      )}
      <div className="ig-albums" style={{ gridTemplateColumns: `repeat(auto-fill, minmax(${size}px, 1fr))` }}>
            {canCreate && naming && <NewAlbum area={area} folder={at} onDone={() => setNaming(false)} />}
            {vaults.map((v) => (
              <button key={v.path}
                      className={"ig-album ig-vault" + (dropOn === "v:" + v.path ? " dropping" : "") + (sel.has(v.path) ? " picked" : "")}
                      title={v.path} data-path={v.path} onClick={clickOr(v.path, () => docs?.onOpenFile(v))}
                      {...(docs?.onDropOnVault ? {
                        onDragOver: (e: React.DragEvent) => {
                          if (!e.dataTransfer.types.includes("Files")) return;
                          e.preventDefault(); e.stopPropagation();
                          e.dataTransfer.dropEffect = "copy";
                          setDropOn("v:" + v.path);
                        },
                        onDragLeave: () => setDropOn((c) => (c === "v:" + v.path ? null : c)),
                        onDrop: (e: React.DragEvent) => {
                          if (!e.dataTransfer.types.includes("Files")) return;
                          e.preventDefault(); e.stopPropagation();
                          setDropOn(null);
                          docs.onDropOnVault!(v, e.dataTransfer);
                        },
                      } : {})}>
                <span className="ig-cover">
                  {pickable.has(v.path) && <Check on={sel.has(v.path)} onPick={(e) => pick(v.path, e)} />}
                  <span className="ig-broken ig-emptyalbum ig-lock"><Icon name="lock" size={40} className="" /></span>
                </span>
                <span className="ig-albumname">{v.name}</span>
                <span className="ig-albumsub">{t("ig_encrypted")}</span>
              </button>
            ))}
            {albums.map((a) => (
              <button key={a.path}
                      className={"ig-album" + (dropOn === "a:" + a.path ? " dropping" : "") + (sel.has(a.path) ? " picked" : "")}
                      title={a.path} data-path={a.path} onClick={clickOr(a.path, () => go(a.path))} {...dropProps(a.path, "a:" + a.path)}>
                <span className="ig-cover">
                  {pickable.has(a.path) && <Check on={sel.has(a.path)} onPick={(e) => pick(a.path, e)} />}
                  {area !== ":documents" && accessOf.get(a.path) && (
                    <AccessBadge access={accessOf.get(a.path)!} className="ig-albumaccess"
                                 onShare={onShare ? () => onShare(a.path) : undefined} />
                  )}
                  {iconOf.has(a.path)
                    ? <AlbumCover icon src={api.prepThumbUrl(area, a.path, Math.round(size * 1.5 * dpr), `icon-${iconOf.get(a.path)}`)} />
                    : a.cover
                    ? <AlbumCover src={api.prepThumbUrl(area, a.cover.path, Math.round(size * 1.5 * dpr), thumbVersion(a.cover))} />
                    : <span className="ig-broken ig-emptyalbum">📁</span>}
                </span>
                <span className="ig-albumname">{a.name}</span>
                <span className="ig-albumsub">
                  {docs ? [
                    onPhone(a.path) && t("phone_on"),
                    `${a.count + a.videos + a.audios + a.others} ${a.count + a.videos + a.audios + a.others === 1 ? "file" : "files"}`,
                    a.albums > 0 && `${a.albums} ${a.albums === 1 ? "folder" : "folders"}`,
                  ].filter(Boolean).join(" · ") : [
                    (a.count > 0 || (!a.videos && !a.audios)) && `${a.count} ${a.count === 1 ? "picture" : "pictures"}`,
                    a.videos > 0 && `${a.videos} ${a.videos === 1 ? "video" : "videos"}`,
                    a.audios > 0 && `${a.audios} audio`,
                    a.albums > 0 && `${a.albums} ${a.albums === 1 ? "folder" : "folders"}`,
                  ].filter(Boolean).join(" · ")}
                </span>
              </button>
            ))}
          </div>
    </>
  );
  const pictures = (
    <>
      {!showAlbums && !sections.length && (
        loading
          ? <p className="muted small ig-empty ig-loading"><span className="mv-ring" aria-hidden />{t("ml_reading")}</p>
          : <p className="muted small ig-empty">{q ? t(docs ? "ig_no_file_match" : "ig_no_match") : t(docs ? "st_nothing_here" : "ig_none_yet")}</p>
      )}
      {drawn.map(([folder, list, rows, sounds, others]) => {
        // The full-screen viewer steps through the pictures, videos and
        // sound only (in Documents, the folder holds other files too).
        const media = docs ? list.filter(shown) : list;
        return (
        <section key={folder} className={"ig-section" + (dropOn === "s:" + folder ? " dropping" : "")}
                 {...dropProps(folder, "s:" + folder)}>
          {(q || (showAlbums && !picturesFirst)) && (
            <header className="ig-head">
              <h3>{q ? (folder ? folder.split("/").pop() : rootLabel) : t(docs ? "ig_files_here" : "ig_pictures_here")}</h3>
              {q && folder.includes("/") && <span className="ig-path">{folder}</span>}
              <span className="ig-count">{list.length}</span>
              <span className="ig-line" aria-hidden />
            </header>
          )}
          <div className="ig-rows">
            {rows.map((row, r) => (
              <div key={r} className="ig-row" style={{ height: Math.round(row.h) }}>
                {row.items.map(({ file, w }) => (
                  <Tile key={file.path} file={file} width={w} grow={row.full}
                        src={api.prepThumbUrl(area, file.path, Math.round(w * dpr), thumbVersion(file))}
                        picked={sel.has(file.path)}
                        onPick={pickable.has(file.path) ? (e) => pick(file.path, e) : undefined}
                        onClick={clickOr(file.path, () => onOpen(media, media.indexOf(file)))} />
                ))}
              </div>
            ))}
          </div>
          {sounds.length > 0 && (
            <div className="ig-sounds">
              {sounds.map((file) => (
                <SoundCard key={file.path} file={file} src={api.prepRawUrl(area, file.path)}
                           picked={sel.has(file.path)}
                           onPick={pickable.has(file.path) ? (e) => pick(file.path, e) : undefined}
                           onClick={clickOr(file.path, () => onOpen(media, media.indexOf(file)))} />
              ))}
            </div>
          )}
          {others.length > 0 && (
            <div className="ig-docs" style={{ gridTemplateColumns: `repeat(auto-fill, minmax(${Math.max(96, Math.round(size * 0.55))}px, 1fr))` }}>
              {others.map((file) => (
                <DocTile key={file.path} file={file}
                         picked={sel.has(file.path)}
                         onPick={pickable.has(file.path) ? (e) => pick(file.path, e) : undefined}
                         onClick={clickOr(file.path, () => docs?.onOpenFile(file))} />
              ))}
            </div>
          )}
        </section>
        );
      })}
      {limit < total && <div ref={more} className="ig-more" aria-hidden />}
    </>
  );
  // The path bar's menu: what can be done here, each only where it may be.
  // Not the top: in Documents that is the user's own folder, which stays.
  const deletable = !!at && at !== top && !!onRemove && pickable.has(at);
  const inMine = !!at && ownTop(at);
  // Earth sync: this folder kept on the phone or not, and with it all that
  // is in it -- the user's own folder too (then the whole of it).
  const hereOnPhone = !!docs && !!at && onPhone(at);
  // The user's own folder is the whole sync, and its rule replaces every
  // folder's below it: asked first.
  const keepHere = (keep: boolean) => {
    if (!at.includes("/") && !window.confirm(t(keep ? "phone_keep_all_ask" : "phone_drop_all_ask"))) return;
    setKeep(at, keep);
  };
  const phoneItem: MenuItem | false = !!docs && phoneRules !== null && !!at && !q && (
    hereOnPhone ? { key: "phone", icon: "phoneOff", label: t("phone_dont_keep"), run: () => keepHere(false) }
      : { key: "phone", icon: "phone", label: t("phone_keep"), run: () => keepHere(true) });
  const menuItems: MenuItem[] = [
    canCreate && { key: "folder", icon: "folderPlus", label: t("vault_new_folder"), run: () => setNaming(true) },
    !!onUploadFiles && !q && mayAdd(at) && { key: "upload", icon: "upload", label: t("vault_upload"), files: (fs: File[]) => onUploadFiles(fs, at) },
    !!docs?.onNewVault && !q && mayAdd(at) && { key: "vault", icon: "lock", label: t("vault_new"), run: () => docs.onNewVault!(at) },
    phoneItem,
    pickable.size > 0 && shownOrder().length > 0 && { key: "select", icon: "check", label: t("ig_select_items"), run: () => setSelecting(true) },
    deletable && { key: "delete", icon: "trash", label: t("ig_delete_folder"), danger: true, run: () => {
      if (!window.confirm(t("ig_delete_folder_ask", { name: crumbs[crumbs.length - 1] ?? at }))) return;
      const up = crumbs.slice(0, -1).join("/");
      onRemove!([at]).then(() => go(up)).catch(() => {});
    } },
    deletable && !!onRenameFolder && { key: "rename", icon: "edit", label: t("ig_rename_folder"), run: () => {
      const was = crumbs[crumbs.length - 1] ?? at;
      const name = window.prompt(t("ig_rename_folder_ask"), was)?.trim();
      if (!name || name === was) return;
      onRenameFolder(at, name).then((to) => { if (to) go(to); });
    } },
    (() => {
      const parent = at.includes("/") ? at.slice(0, at.lastIndexOf("/")) : "";
      return !!onFolderIcon && !q && !!hereCover && !!parent && accessOf.get(parent)?.level === "manage" && {
        key: "parenticon", icon: "folder", label: t("ig_parent_icon"),
        run: () => { onFolderIcon(hereCover, parent).catch(() => {}); },
      };
    })(),
    // Images' bin is each user's own: only in their own folder.
    !!(docs?.onBin ?? (inMine && onBin)) && { key: "bin", icon: "trash", label: t("bin_title"), run: (docs?.onBin ?? onBin)! },
  ].filter(Boolean) as MenuItem[];

  return (
    <div ref={box} className={"ig-scroll" + (at ? " nested" : "") + (selecting ? " selecting" : "") + (dropOn === "bg" ? " dropping" : "")}
         {...dropProps(at, "bg")} {...longPress}>
      {/* At the top too: the library's name, and the menu. */}
      {(
        <nav className="ig-crumbs">
          {phone && selBar ? selBar : <>
          {/* Up one folder, as the other back bars in Media. */}
          {at !== top && (
            <button className="ghost ig-up" title={t("back")} aria-label={t("back")}
                    onClick={() => go(under(shownCrumbs.slice(0, -1)))}>
              <Icon name="left" size={16} className="back-bar-arrow" />
            </button>
          )}
          {at !== top
            ? <button className="ghost ig-crumb" onClick={() => go(top)}>{rootLabel}</button>
            : <span className="ig-here">{rootLabel}</span>}
          {/* A phone: the folders between the top and the open one are a
              "…" (up one level, their path in its tooltip), so the bar
              stays one line of whole words. */}
          {phone && shownCrumbs.length > 1 && (
            <span className="ig-crumbpart">
              <span className="ig-sep" aria-hidden>›</span>
              <button className="ghost ig-crumb" title={shownCrumbs.slice(0, -1).join(" › ")}
                      onClick={() => go(under(shownCrumbs.slice(0, -1)))}>…</button>
            </span>
          )}
          {shownCrumbs.map((c, i) => (phone && i < shownCrumbs.length - 1) ? null : (
            <span key={i} className="ig-crumbpart">
              <span className="ig-sep" aria-hidden>›</span>
              {i < shownCrumbs.length - 1
                ? <button className="ghost ig-crumb" onClick={() => go(under(shownCrumbs.slice(0, i + 1)))}>{c}</button>
                : <span className="ig-here">{c}</span>}
            </span>
          ))}
          {/* Documents is private by design: no sharing badges there. */}
          {area !== ":documents" && at && accessOf.get(at) && (
            <AccessBadge access={accessOf.get(at)!} className="ig-crumbaccess"
                         onShare={onShare ? () => onShare(at) : undefined} />
          )}
          {hereOnPhone && (
            <span className="ig-phoneon" title={t("phone_on")}>
              <Icon name="phone" size={16} className="" />
            </span>
          )}
          {selBar}
          {!selBar && menuItems.length > 0 && <span className="ig-crumbtool"><GalleryMenu items={menuItems} /></span>}
          </>}
        </nav>
      )}
      {/* Inside an album its own pictures come first and its folders after;
          at the top, where the albums are what you came for, the other way
          round. */}
      {picturesFirst ? <>{pictures}{albumsBlock}</> : <>{albumsBlock}{pictures}</>}
    </div>
  );
}

/** A new folder, here (the menu's New folder): its name typed on a card
 *  first among the folders; the new folder is the maker's
 *  (image_access.claim), and it appears as soon as the listing is read
 *  again (the server says so). An empty name, Esc or a tap away drop it. */
function NewAlbum({ area, folder, onDone }: { area: string; folder: string; onDone: () => void }) {
  const { t } = useT();
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const create = async () => {
    const n = name.trim();
    if (!n) { onDone(); return; }
    setBusy(true);
    setError("");
    try {
      await api.prepMkdir(area, folder, n);
      onDone();
    } catch (e) {
      setError(String(e).replace(/^Error:\s*/, ""));
      setBusy(false);
    }
  };
  return (
    <div className="ig-album ig-newalbum editing">
      <span className="ig-cover"><span className="ig-newplus" aria-hidden>📁</span></span>
      <input className="ig-newname" autoFocus placeholder={t("ig_folder_name")} value={name} disabled={busy}
             onChange={(e) => setName(e.target.value)}
             onBlur={() => { if (!name.trim()) onDone(); }}
             onKeyDown={(e) => {
               if (e.key === "Enter") { e.preventDefault(); create(); }
               if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onDone(); }
             }} />
      <span className={"ig-albumsub" + (error ? " error" : "")}>{error || (busy ? t("vault_creating") : t("ig_enter_esc"))}</span>
    </div>
  );
}

type MenuItem = { key: string; icon: IconName; label: string; danger?: boolean; run?: () => void; files?: (fs: File[]) => void };

/** The path bar's ⋮: a short list of what can be done in the open folder.
 *  An item with `files` picks files from the device. A tap elsewhere or
 *  Back puts it away. */
function GalleryMenu({ items }: { items: MenuItem[] }) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLSpanElement>(null);
  useBackToClose(() => setOpen(false), open);
  useEffect(() => {
    if (!open) return;
    const down = (e: PointerEvent) => { if (!boxRef.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", down);
    return () => document.removeEventListener("pointerdown", down);
  }, [open]);
  return (
    <span className="ig-add" ref={boxRef}>
      <button className={"ghost ig-addbtn" + (open ? " open" : "")} title={t("more")} aria-label={t("more")}
              aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name="more" size={18} className="" />
      </button>
      {open && (
        <div className="ig-addmenu">
          {items.map((it) => it.files ? (
            <label key={it.key} className="ig-additem">
              <Icon name={it.icon} size={16} className="" />
              {it.label}
              <input type="file" multiple hidden onChange={(e) => {
                const fs = Array.from(e.target.files ?? []);
                e.target.value = "";
                setOpen(false);
                if (fs.length) it.files!(fs);
              }} />
            </label>
          ) : (
            <button key={it.key} className={"ig-additem" + (it.danger ? " danger" : "")}
                    onClick={() => { setOpen(false); it.run?.(); }}>
              <Icon name={it.icon} size={16} className="" />
              {it.label}
            </button>
          ))}
        </div>
      )}
    </span>
  );
}

/** A file's type, as the short tag on its tile ("PDF", "DOCX") and the
 *  colour family it is drawn in. */
export function docType(name: string): { ext: string; tone: string } {
  const m = /\.([a-z0-9]{1,5})$/i.exec(name);
  const ext = m ? m[1].toLowerCase() : "";
  const tone = ext === "pdf" ? "pdf"
    : /^(doc|docx|odt|rtf|pages)$/.test(ext) ? "doc"
    : /^(xls|xlsx|ods|csv|numbers)$/.test(ext) ? "sheet"
    : /^(ppt|pptx|odp|key)$/.test(ext) ? "slides"
    : /^(zip|rar|7z|tar|gz|bz2|xz)$/.test(ext) ? "archive"
    : /^(txt|md|log|json|xml|yml|yaml|ini|cfg)$/.test(ext) ? "text"
    : "other";
  return { ext: ext.toUpperCase() || "FILE", tone };
}

/** Documents: a file that is not a picture -- a page with its type on it,
 *  its name and size under it. */
function DocTile({ file, picked, onPick, onClick }: {
  file: StagedFile; picked: boolean; onPick?: (e: React.MouseEvent) => void; onClick: (e: React.MouseEvent) => void;
}) {
  const { ext, tone } = docType(file.name);
  return (
    <button className={"ig-doc" + (picked ? " picked" : "")} title={file.path} onClick={onClick} data-path={file.path}>
      <span className={"ig-docpage tone-" + tone}>
        {onPick && <Check on={picked} onPick={onPick} />}
        <svg viewBox="0 0 48 60" aria-hidden>
          <path d="M6 2h26l14 14v40a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2Z" />
          <path d="M32 2v12a2 2 0 0 0 2 2h12" />
        </svg>
        <span className="ig-docext">{ext}</span>
      </span>
      <span className="ig-docname">{file.name}</span>
      <span className="ig-docsize">{fmtSize(file.size)}</span>
    </button>
  );
}

/** A folder card's cover: a picture from inside it, or (`icon`) the
 *  folder's own icon -- both edge to edge. */
function AlbumCover({ src, icon }: { src: string; icon?: boolean }) {
  const [state, setState] = useState<"loading" | "ok" | "error">("loading");
  return state === "error" ? <span className="ig-broken">{icon ? "📁" : "🖼️"}</span> : (
    <img className={state + (icon ? " ig-icon" : "")} src={src} alt="" loading="lazy" decoding="async" draggable={false}
         onLoad={() => setState("ok")} onError={() => setState("error")} />
  );
}

/** Videos a browser plays by itself (prep.py's BROWSER_VIDEO). Others
 *  (.avi, .mpg, ...) stay out of the gallery until converted to MP4. */
const PLAYABLE = /\.(mp4|m4v|webm|mov)$/i;
export const isVideo = (f: StagedFile) => f.kind === "video" && PLAYABLE.test(f.name);
/** Sound a browser plays by itself (the server serves any audio raw). */
const PLAYABLE_AUDIO = /\.(mp3|m4a|aac|ogg|oga|opus|wav|flac)$/i;
/** What a thumbnail's URL changes with: the file, and a video's picked frame. */
const thumbVersion = (f: StagedFile) => (f.poster ? `${f.modified}-${f.poster}` : f.modified);
export const isAudio = (f: StagedFile) => f.kind === "audio" && PLAYABLE_AUDIO.test(f.name);
/** What the gallery shows: pictures, and the videos and sound it can play. */
export const shown = (f: StagedFile) => f.kind === "image" || isVideo(f) || isAudio(f);

/** Where to move the picked things: the folders they may go to, narrowed
 *  by typing; a click moves them there. Closes on a click elsewhere or Esc. */
function MovePicker({ folders, onPick, onClose }: {
  folders: string[]; onPick: (to: string) => void; onClose: () => void;
}) {
  const { t } = useT();
  const [filter, setFilter] = useState("");
  const box = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) onClose(); };
    window.addEventListener("mousedown", away);
    return () => window.removeEventListener("mousedown", away);
  }, [onClose]);
  const f = filter.trim().toLowerCase();
  const list = f ? folders.filter((p) => p.toLowerCase().includes(f)) : folders;
  // Unfiltered, as a tree: the folders a destination is in come above it,
  // greyed and not clickable (a folder shared deep inside someone else's,
  // such as one in webe_m2/Family, still shows where it is). Sorted folder
  // by folder, so a child sits under its own parent ("a/x" after "a", not
  // after "a b").
  const rows = useMemo(() => {
    if (f) return list.map((p) => ({ p, parent: false }));
    const can = new Set(folders);
    const all = new Set(folders);
    for (const p of folders) {
      const parts = p.split("/");
      for (let i = 1; i < parts.length; i++) all.add(parts.slice(0, i).join("/"));
    }
    const cmp = (a: string, b: string) => {
      const x = a ? a.split("/") : [], y = b ? b.split("/") : [];
      for (let i = 0; i < Math.min(x.length, y.length); i++) {
        const c = byName(x[i], y[i]);
        if (c) return c;
      }
      return x.length - y.length;
    };
    return [...all].sort(cmp).map((p) => ({ p, parent: !can.has(p) }));
  }, [folders, f]);
  return (
    <div ref={box} className="ig-picker">
      <input autoFocus placeholder={t("ig_filter_folders")} value={filter} onChange={(e) => setFilter(e.target.value)}
             onKeyDown={(e) => {
               if (e.key === "Escape") { e.stopPropagation(); onClose(); }
               if (e.key === "Enter" && list.length === 1) onPick(list[0]);
             }} />
      <div className="ig-pickerlist">
        {rows.map(({ p, parent }) => {
          const depth = p ? p.split("/").length - 1 : 0;
          if (parent) return (
            <span key={p} className="ig-pickparent" title={p} style={{ paddingLeft: 10 + depth * 14 }}>
              {p.split("/").pop()}
            </span>
          );
          return (
            <button key={p || "/"} onClick={() => onPick(p)} title={p || t("ig_top_title")}
                    style={{ paddingLeft: 10 + (f ? 0 : depth * 14) }}>
              <span className="ig-pickname">{p ? p.split("/").pop() : t("ig_top")}</span>
              {f && p.includes("/") && <span className="ig-pickpath">{p.slice(0, p.lastIndexOf("/"))}</span>}
            </button>
          );
        })}
        {!list.length && <span className="ig-picknone">{t("ig_no_folder")}</span>}
      </div>
    </div>
  );
}

/** The tick on a tile or card: shown on hover, and always once picked. */
function Check({ on, onPick }: { on: boolean; onPick: (e: React.MouseEvent) => void }) {
  const { t } = useT();
  return (
    <span role="checkbox" aria-checked={on} title={on ? t("ig_unselect") : t("ig_select")}
          className={"ig-check" + (on ? " on" : "")} onClick={onPick}>✓</span>
  );
}

function Tile({ file, src, width, grow, onClick, picked, onPick }: {
  file: StagedFile; src: string; width: number; grow: boolean; onClick: (e: React.MouseEvent) => void;
  picked: boolean; onPick?: (e: React.MouseEvent) => void;
}) {
  const [state, setState] = useState<"loading" | "ok" | "error">("loading");
  // Its place in the row is fixed before the thumbnail arrives: nothing
  // moves when it does.
  return (
    <button className={"ig-tile " + state + (picked ? " picked" : "")} onClick={onClick} title={file.name} data-path={file.path}
            style={{ flex: grow ? `${width} 1 0` : `0 0 ${Math.round(width)}px` }}>
      {state !== "error" ? (
        <img src={src} alt={file.name} loading="lazy" decoding="async" draggable={false}
             onLoad={() => setState("ok")} onError={() => setState("error")} />
      ) : (
        <span className="ig-broken">{file.name.split(".").pop()?.toUpperCase()}</span>
      )}
      {isVideo(file) && <span className="ig-play" aria-hidden>▶</span>}
      {onPick && <Check on={picked} onPick={onPick} />}
      <span className="ig-caption">{file.name.replace(/\.[^.]+$/, "")}</span>
    </button>
  );
}

/** A sound file in the gallery: its name, how long it plays (read from the
 *  file's header by the browser once the card comes into view — a range
 *  request, not the whole file) and when it was last changed. */
function SoundCard({ file, src, onClick, picked, onPick }: {
  file: StagedFile; src: string; onClick: (e: React.MouseEvent) => void;
  picked: boolean; onPick?: (e: React.MouseEvent) => void;
}) {
  const { lang } = useT();
  const ref = useRef<HTMLButtonElement | null>(null);
  const [length, setLength] = useState<number | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    let probe: HTMLAudioElement | null = null;
    const io = new IntersectionObserver((seen) => {
      if (!seen.some((x) => x.isIntersecting) || probe) return;
      io.disconnect();
      probe = new Audio();
      probe.preload = "metadata";
      probe.onloadedmetadata = () => { if (probe && isFinite(probe.duration)) setLength(probe.duration); };
      probe.src = src;
    }, { rootMargin: "400px 0px" });
    io.observe(el);
    return () => {
      io.disconnect();
      if (probe) { probe.removeAttribute("src"); probe.load(); }
    };
  }, [src]);
  const ext = file.name.split(".").pop()?.toUpperCase();
  return (
    <button ref={ref} className={"ig-sound" + (picked ? " picked" : "")} onClick={onClick} title={file.name} data-path={file.path}>
      {onPick && <Check on={picked} onPick={onPick} />}
      <span className="ig-soundicon" aria-hidden>♪</span>
      <span className="ig-soundtext">
        <span className="ig-soundname">{file.name.replace(/\.[^.]+$/, "")}</span>
        <span className="ig-soundmeta">
          {[length !== null ? fmtLength(length) : null, ext,
            file.modified ? new Date(file.modified * 1000).toLocaleDateString(lang,
              { day: "numeric", month: "short", year: "numeric" }) : null].filter(Boolean).join(" · ")}
        </span>
      </span>
    </button>
  );
}

function fmtLength(sec: number): string {
  const s = Math.round(sec);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`;
}

/** A picture full screen, over everything — or a video or a sound file,
 *  playing, with the browser's own controls. ← → (or the side arrows, or a swipe) step
 *  through `list`; Esc, the ← or a click beside the picture closes it. The
 *  neighbouring pictures are loaded ahead, so stepping is instant.
 *  Right-click on the picture offers Delete to whoever may manage its
 *  folder (`mayDelete`); it deletes for good, so it asks a second click. */
export function ImageViewer({ area, list, index, onIndex, onClose, mayDelete, onDelete, mayOwn, onPoster, mayFolderIcon, onFolderIcon }: {
  area: string;
  list: StagedFile[];
  index: number;
  onIndex: (i: number) => void;
  onClose: () => void;
  mayDelete?: (file: StagedFile) => boolean;
  onDelete?: (file: StagedFile) => Promise<void>;
  /** Whether this user owns the file: only an owner picks a video's
   *  thumbnail; `onPoster` hands the picked frame (a JPEG) on. */
  mayOwn?: (file: StagedFile) => boolean;
  onPoster?: (file: StagedFile, jpeg: Blob) => Promise<void>;
  /** Whether this user may set the icon of the picture's folder (they
   *  manage it); `onFolderIcon` makes the picture that icon. */
  mayFolderIcon?: (file: StagedFile) => boolean;
  /** `at`: where the square picked on the picture is (0-1 along its
   *  width and height; see api/services/folder_icons.py); `frame`, for a
   *  video, the frame on screen (a JPEG). */
  onFolderIcon?: (file: StagedFile, at: { x: number; y: number }, frame?: Blob) => Promise<void>;
}) {
  const { t } = useT();
  useBackToClose(onClose);
  const file = list[index];
  const [loaded, setLoaded] = useState(false);
  // The viewer's own zoom, by touch: pinch (1-5x, around the fingers), one
  // finger pans while zoomed, a double tap toggles 2.5x. Unzoomed, a swipe
  // steps to the next picture; zoomed, it never does. The browser's page
  // zoom is off in here (touch-action: none), so nothing else scrolls.
  const [zoom, setZoom] = useState({ s: 1, x: 0, y: 0 });
  const [gesturing, setGesturing] = useState(false);
  const zoomRef = useRef(zoom);
  zoomRef.current = zoom;
  const imgRef = useRef<HTMLImageElement | null>(null);
  const pts = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<{ kind: "pan" | "pinch"; x0: number; y0: number; s0: number; tx0: number; ty0: number; d0: number } | null>(null);
  // A drag or pinch is not a tap: the click that follows it closes nothing.
  const moved = useRef(false);
  const lastTap = useRef(0);
  // The right-click menu: where it opened, and whether Delete is armed.
  const [menu, setMenu] = useState<{ x: number; y: number; armed: boolean } | null>(null);
  const [deleting, setDeleting] = useState(false);
  // The top bar's ⋮: what can be done with this file (Delete armed or not),
  // and the last word on a folder icon being set.
  const [actions, setActions] = useState<{ armed: boolean } | null>(null);
  const [iconNote, setIconNote] = useState<{ text: string; bad?: boolean } | null>(null);
  // Picking the folder icon's square on the picture: where it is (0-1 of
  // the room it has along each side), the picture's drawn box on screen,
  // a drag under way, and whether it is being saved.
  const [crop, setCrop] = useState<{ x: number; y: number } | null>(null);
  const [cropBox, setCropBox] = useState<{ left: number; top: number; w: number; h: number } | null>(null);
  const cropDrag = useRef<{ px: number; py: number; x0: number; y0: number } | null>(null);
  const [cropSaving, setCropSaving] = useState(false);
  useEffect(() => {
    if (!crop) return;
    // The picture (or the video's frame) as drawn: its element's box,
    // less what object-fit: contain leaves empty around it.
    const measure = () => {
      const v = videoRef.current, i = imgRef.current;
      const el = v ?? i;
      const nw = v ? v.videoWidth : i?.naturalWidth ?? 0, nh = v ? v.videoHeight : i?.naturalHeight ?? 0;
      if (!el || !nw || !nh) return;
      const r = el.getBoundingClientRect();
      const k = Math.min(r.width / nw, r.height / nh);
      const w = nw * k, h = nh * k;
      setCropBox({ left: r.left + (r.width - w) / 2, top: r.top + (r.height - h) / 2, w, h });
    };
    measure();
    // Once more after the zoom-out has settled (it eases over 0.25 s).
    const later = window.setTimeout(measure, 300);
    window.addEventListener("resize", measure);
    return () => { window.clearTimeout(later); window.removeEventListener("resize", measure); };
  }, [!!crop, loaded]);
  const go = (d: number) => {
    const i = index + d;
    if (i >= 0 && i < list.length) onIndex(i);
  };

  // A paused video, and the frame on screen sent as its thumbnail.
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [paused, setPaused] = useState(false);
  const [posterNote, setPosterNote] = useState("");
  // "Use as thumbnail" sits just under the video, clear of its controls,
  // where the screen has room for it (null: the bottom edge, as a fallback).
  const [posterTop, setPosterTop] = useState<number | null>(null);
  useEffect(() => {
    if (!paused) return;
    const place = () => {
      const r = videoRef.current?.getBoundingClientRect();
      // innerHeight is what is visible (Chrome's own bars excluded). No room
      // below (Chrome): just under the top bar, clear of the video's controls.
      const top = document.querySelector(".iv-top")?.getBoundingClientRect().bottom ?? 60;
      setPosterTop(r && r.bottom + 48 <= window.innerHeight ? r.bottom + 6 : top + 8);
    };
    place();
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, [paused, file?.path]);
  useEffect(() => { setLoaded(false); setMenu(null); setActions(null); setIconNote(null); setCrop(null); setPaused(false); setPosterNote(""); setZoom({ s: 1, x: 0, y: 0 }); }, [file?.path]);
  /** The video's frame exactly as shown, no wider than 1920 (thumbnails
   *  are at most 960), and under the 1 MB the site takes in one request
   *  (nginx): a JPEG, or null. */
  const grabFrame = async (): Promise<Blob | null> => {
    const v = videoRef.current;
    if (!v || !v.videoWidth) return null;
    const scale = Math.min(1, 1920 / v.videoWidth);
    const c = document.createElement("canvas");
    c.width = Math.round(v.videoWidth * scale);
    c.height = Math.round(v.videoHeight * scale);
    c.getContext("2d")!.drawImage(v, 0, 0, c.width, c.height);
    let jpeg: Blob | null = null;
    for (const quality of [0.9, 0.8, 0.65, 0.5]) {
      jpeg = await new Promise<Blob | null>((ok) => c.toBlob(ok, "image/jpeg", quality));
      if (!jpeg || jpeg.size < 950_000) break;
    }
    return jpeg;
  };
  const usePoster = async () => {
    if (!videoRef.current || !onPoster) return;
    const jpeg = await grabFrame();
    if (!jpeg) { setPosterNote(t("ig_no_frame")); return; }
    setPosterNote(t("saving"));
    try {
      await onPoster(file, jpeg);
      setPosterNote(t("ig_thumb_set"));
    } catch (e) {
      setPosterNote(String(e).replace(/^Error:\s*/, ""));
    }
  };
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (crop) {
        // Picking the square: arrows move it, Enter takes it, Esc gives up.
        const d = e.key === "ArrowLeft" || e.key === "ArrowUp" ? -0.05 : e.key === "ArrowRight" || e.key === "ArrowDown" ? 0.05 : 0;
        if (e.key === "Escape") setCrop(null);
        else if (e.key === "Enter") saveCrop();
        else if (d) setCrop({ x: Math.min(1, Math.max(0, crop.x + d)), y: Math.min(1, Math.max(0, crop.y + d)) });
        else return;
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      if (e.key === "Escape") { if (menu) setMenu(null); else if (actions) setActions(null); else onClose(); }
      else if (e.key === "ArrowLeft") go(-1);
      else if (e.key === "ArrowRight") go(1);
      else return;
      e.preventDefault();
      e.stopPropagation();
    };
    // Capture: the page's own arrow keys (turning cover pages) wait.
    window.addEventListener("keydown", key, true);
    return () => window.removeEventListener("keydown", key, true);
  });
  // The neighbours, ahead of time.
  useEffect(() => {
    for (const d of [-1, 1]) {
      const n = list[index + d];
      if (n && n.kind === "image") new Image().src = api.prepRawUrl(area, n.path);
    }
  }, [area, list, index]);

  /** Keep a zoomed picture over the screen: it pans no further than its
   *  own edges. */
  const clamp = (z: { s: number; x: number; y: number }) => {
    const el = imgRef.current;
    if (!el || z.s <= 1) return { s: 1, x: 0, y: 0 };
    const mx = (el.offsetWidth * (z.s - 1)) / 2, my = (el.offsetHeight * (z.s - 1)) / 2;
    return { s: z.s, x: Math.max(-mx, Math.min(mx, z.x)), y: Math.max(-my, Math.min(my, z.y)) };
  };
  /** Zoom to `s`, keeping the picture's point under (px, py) where it is. */
  const zoomAt = (s: number, px: number, py: number, from = zoomRef.current, at = { x: px, y: py }) => {
    const cx = window.innerWidth / 2, cy = window.innerHeight / 2;
    const ux = (at.x - cx - from.x) / from.s, uy = (at.y - cy - from.y) / from.s;
    return clamp({ s, x: px - cx - ux * s, y: py - cy - uy * s });
  };
  const touchProps = {
    onPointerDown: (e: React.PointerEvent) => {
      if (e.pointerType !== "touch" || crop) return;
      pts.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      const z = zoomRef.current;
      if (pts.current.size === 1) {
        moved.current = false;
        gesture.current = { kind: "pan", x0: e.clientX, y0: e.clientY, s0: z.s, tx0: z.x, ty0: z.y, d0: 0 };
      } else if (pts.current.size === 2 && !isAudio(file) && !isVideo(file)) {
        const [a, b] = [...pts.current.values()];
        gesture.current = { kind: "pinch", x0: (a.x + b.x) / 2, y0: (a.y + b.y) / 2, s0: z.s, tx0: z.x, ty0: z.y,
                            d0: Math.hypot(a.x - b.x, a.y - b.y) || 1 };
        moved.current = true;
        setGesturing(true);
      }
    },
    onPointerMove: (e: React.PointerEvent) => {
      if (!pts.current.has(e.pointerId)) return;
      pts.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      const g = gesture.current;
      if (!g) return;
      if (g.kind === "pinch" && pts.current.size >= 2) {
        const [a, b] = [...pts.current.values()];
        const s = Math.max(1, Math.min(5, g.s0 * Math.hypot(a.x - b.x, a.y - b.y) / g.d0));
        setZoom(zoomAt(s, (a.x + b.x) / 2, (a.y + b.y) / 2, { s: g.s0, x: g.tx0, y: g.ty0 }, { x: g.x0, y: g.y0 }));
      } else if (g.kind === "pan") {
        const dx = e.clientX - g.x0, dy = e.clientY - g.y0;
        if (Math.abs(dx) > 8 || Math.abs(dy) > 8) moved.current = true;
        if (g.s0 > 1) {
          setGesturing(true);
          setZoom(clamp({ s: g.s0, x: g.tx0 + dx, y: g.ty0 + dy }));
        }
      }
    },
    onPointerUp: (e: React.PointerEvent) => {
      if (!pts.current.has(e.pointerId)) return;
      pts.current.delete(e.pointerId);
      const g = gesture.current;
      if (pts.current.size > 0) {
        // One finger left of a pinch: it pans from here.
        const [a] = [...pts.current.values()];
        const z = zoomRef.current;
        gesture.current = { kind: "pan", x0: a.x, y0: a.y, s0: z.s, tx0: z.x, ty0: z.y, d0: 0 };
        return;
      }
      gesture.current = null;
      setGesturing(false);
      if (!g) return;
      if (g.kind === "pan" && g.s0 === 1) {
        const dx = e.clientX - g.x0, dy = e.clientY - g.y0;
        if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy)) { go(dx < 0 ? 1 : -1); return; }
      }
      // A double tap on the picture: 2.5x there, or back to the whole of it.
      if (!moved.current && e.target === imgRef.current) {
        const now = Date.now();
        if (now - lastTap.current < 300) {
          lastTap.current = 0;
          setZoom(zoomRef.current.s > 1 ? { s: 1, x: 0, y: 0 } : zoomAt(2.5, e.clientX, e.clientY));
        } else lastTap.current = now;
      }
    },
    onPointerCancel: (e: React.PointerEvent) => {
      pts.current.delete(e.pointerId);
      if (!pts.current.size) { gesture.current = null; setGesturing(false); }
    },
  };
  const zoomed = zoom.s > 1;
  const media = useMediaActions(file ? api.prepRawUrl(area, file.path) : "", file?.name ?? "",
                                { saved: t("ig_saved"), failed: t("ig_dl_failed"), tooBig: t("ig_share_too_big") });
  const busy = media.state.kind === "loading" ? media.state.op : null;

  if (!file) return null;
  const mayRemove = !!onDelete && !!mayDelete?.(file);
  const mayIcon = (file.kind === "image" || isVideo(file)) && !!file.folder && !!onFolderIcon && !!mayFolderIcon?.(file);
  // Use as folder icon: first the square, on the picture.
  const makeIcon = () => {
    setActions(null);
    setIconNote(null);
    setZoom({ s: 1, x: 0, y: 0 });
    // A video holds still on the frame the square is placed on.
    videoRef.current?.pause();
    setCrop({ x: 0.5, y: 0.5 });
  };
  async function saveCrop() {
    if (!crop || cropSaving) return;
    setCropSaving(true);
    try {
      let frame: Blob | undefined;
      if (isVideo(file)) {
        frame = (await grabFrame()) ?? undefined;
        if (!frame) throw new Error(t("ig_no_frame"));
      }
      await onFolderIcon!(file, crop, frame);
      setCrop(null);
      setIconNote({ text: t("ig_folder_icon_set") });
    } catch (e) {
      setIconNote({ text: String(e).replace(/^Error:\s*/, ""), bad: true });
    } finally {
      setCropSaving(false);
    }
  }
  // The square: as wide as the picture's short side, where `crop` puts it.
  const side = cropBox ? Math.min(cropBox.w, cropBox.h) : 0;
  const square = crop && cropBox ? {
    left: cropBox.left + (cropBox.w - side) * crop.x, top: cropBox.top + (cropBox.h - side) * crop.y, size: side,
  } : null;
  /** Put the square's middle at (px, py) on the screen, as far as it goes. */
  const cropTo = (px: number, py: number) => {
    if (!cropBox) return;
    const fx = cropBox.w > side ? (px - cropBox.left - side / 2) / (cropBox.w - side) : 0.5;
    const fy = cropBox.h > side ? (py - cropBox.top - side / 2) / (cropBox.h - side) : 0.5;
    setCrop({ x: Math.min(1, Math.max(0, fx)), y: Math.min(1, Math.max(0, fy)) });
  };
  const openMenu = (e: React.MouseEvent) => {
    // Without the right to delete, the browser's own menu stays.
    if (!mayRemove) return;
    e.preventDefault();
    e.stopPropagation();
    setMenu({ x: e.clientX, y: e.clientY, armed: false });
  };
  return (
    <div className="iv-overlay" {...touchProps}
         onClick={() => { if (moved.current) { moved.current = false; return; } if (crop) return; if (menu) setMenu(null); else if (actions) setActions(null); else onClose(); }}>
      <div className="iv-top" onClick={(e) => e.stopPropagation()}>
        <button className="iv-btn iv-back" onClick={onClose} title={t("ig_back_esc")}>
          <Icon name="left" size={20} className="" />
        </button>
        <span className="iv-name" title={file.path}>{file.name}</span>
        <span className="iv-meta">
          {file.folder || t("ig_pictures")} · {fmtSize(file.size)} · {index + 1} / {list.length}
        </span>
        {media.state.kind === "note" &&
          <span className={"iv-note" + (media.state.bad ? " bad" : "")}>{media.state.text}</span>}
        {iconNote && <span className={"iv-note" + (iconNote.bad ? " bad" : "")}>{iconNote.text}</span>}
        {/* Browser share after a slow download: the second tap stays out of
            the menu, where it can be seen. */}
        {media.canShare && media.state.kind === "ready" && (
          <button className="iv-btn iv-ready" onClick={media.share}>
            <Icon name="share" size={18} className="" /> {t("ig_share_ready")}
          </button>
        )}
        <button className={"iv-btn" + (busy ? " busy" : "") + (actions ? " open" : "")} title={t("more")} aria-label={t("more")}
                aria-expanded={!!actions} onClick={() => setActions(actions ? null : { armed: false })}>
          {busy ? <span className="mv-ring" aria-hidden /> : <Icon name="more" size={18} className="" />}
        </button>
        {actions && (
          <div className="mv-menu iv-actions" onClick={(e) => e.stopPropagation()} onContextMenu={(e) => e.preventDefault()}>
            <a href={api.prepRawUrl(area, file.path, true)} download={file.name}
               onClick={(e) => { if (media.download()) e.preventDefault(); setActions(null); }}>
              <Icon name="download" size={16} className="" /> {t("ig_download")}
            </a>
            {media.canShare && (
              <button disabled={!!busy} onClick={() => { setActions(null); media.share(); }}>
                <Icon name="share" size={16} className="" /> {t("ig_share")}
              </button>
            )}
            {mayIcon && (
              <button onClick={makeIcon} title={t("ig_folder_icon_title", { folder: file.folder.split("/").pop() ?? file.folder })}>
                <Icon name="folder" size={16} className="" /> {t("ig_folder_icon")}
              </button>
            )}
            {mayRemove && (
              <button className={"danger" + (actions.armed ? " armed" : "")} disabled={deleting}
                      onClick={async () => {
                        if (!actions.armed) { setActions({ armed: true }); return; }
                        setDeleting(true);
                        try { await onDelete!(file); } finally { setDeleting(false); setActions(null); }
                      }}>
                {deleting ? t("ig_deleting") : actions.armed ? t("ig_delete_name_confirm", { name: file.name }) : `🗑 ${t("delete")}`}
              </button>
            )}
          </div>
        )}
        {media.state.kind === "loading" &&
          <span className={"iv-progress" + (media.state.p === null ? " unknown" : "")}
                style={{ width: media.state.p === null ? undefined : `${Math.round(media.state.p * 100)}%` }} />}
      </div>
      {!loaded && <span className="mv-ring iv-spin" aria-hidden />}
      {isAudio(file) ? (
        <div key={file.path} className="iv-audio" onClick={(e) => { e.stopPropagation(); setMenu(null); }}
             onContextMenu={openMenu}>
          <span className="iv-audionote" aria-hidden>♪</span>
          <audio src={api.prepRawUrl(area, file.path)} controls autoPlay
                 onLoadedData={() => setLoaded(true)} onError={() => setLoaded(true)} />
        </div>
      ) : isVideo(file) ? (
        <video key={file.path} ref={videoRef} className={"iv-img" + (loaded ? " in" : "")} src={api.prepRawUrl(area, file.path)}
               controls autoPlay playsInline onLoadedData={() => setLoaded(true)}
               onPause={() => setPaused(true)} onPlay={() => { setPaused(false); setPosterNote(""); }}
               onClick={(e) => { e.stopPropagation(); setMenu(null); }} onContextMenu={openMenu} />
      ) : (
        <img key={file.path} ref={imgRef} src={api.prepRawUrl(area, file.path)}
             className={"iv-img" + (loaded ? " in" : "") + (zoomed ? " zoomed" : "") + (gesturing ? " gesturing" : "")}
             style={zoomed ? { transform: `translate(${zoom.x}px, ${zoom.y}px) scale(${zoom.s})` } : undefined}
             alt={file.name} onLoad={() => setLoaded(true)} draggable={false}
             onClick={(e) => { e.stopPropagation(); setMenu(null); }} onContextMenu={openMenu} />
      )}
      {isVideo(file) && paused && !crop && onPoster && mayOwn?.(file) && (
        <div className="iv-poster" style={posterTop === null ? undefined : { top: posterTop, bottom: "auto" }}
             onClick={(e) => e.stopPropagation()}>
          <button onClick={usePoster} disabled={posterNote === t("saving")}
                  title={t("ig_thumb_title")}>🖼 {t("ig_use_thumb")}</button>
          {posterNote && <span className="iv-posternote">{posterNote}</span>}
        </div>
      )}
      {menu && (
        <div className="mv-menu iv-menu" style={{ left: menu.x, top: menu.y }}
             onClick={(e) => e.stopPropagation()} onContextMenu={(e) => e.preventDefault()}>
          <button className={"danger" + (menu.armed ? " armed" : "")} disabled={deleting}
                  onClick={async () => {
                    if (!menu.armed) { setMenu({ ...menu, armed: true }); return; }
                    setDeleting(true);
                    try { await onDelete!(file); } finally { setDeleting(false); setMenu(null); }
                  }}>
            {deleting ? t("ig_deleting") : menu.armed ? t("ig_delete_name_confirm", { name: file.name }) : `🗑 ${t("delete")}`}
          </button>
        </div>
      )}
      {/* While the square is picked, a tap anywhere moves it there: the
          picture (or the video, which would play) under it gets none. */}
      {crop && (
        <div className="iv-cropcatch" onClick={(e) => { e.stopPropagation(); cropTo(e.clientX, e.clientY); }}
             onPointerDown={(e) => e.stopPropagation()} onContextMenu={(e) => e.preventDefault()} />
      )}
      {square && (
        <div className={"iv-crop" + (cropDrag.current ? " dragging" : "")}
             style={{ left: square.left, top: square.top, width: square.size, height: square.size }}
             onClick={(e) => e.stopPropagation()}
             onPointerDown={(e) => {
               e.stopPropagation();
               (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
               cropDrag.current = { px: e.clientX, py: e.clientY, x0: crop!.x, y0: crop!.y };
             }}
             onPointerMove={(e) => {
               const d = cropDrag.current;
               if (!d || !cropBox) return;
               e.stopPropagation();
               const fx = cropBox.w > side ? d.x0 + (e.clientX - d.px) / (cropBox.w - side) : 0.5;
               const fy = cropBox.h > side ? d.y0 + (e.clientY - d.py) / (cropBox.h - side) : 0.5;
               setCrop({ x: Math.min(1, Math.max(0, fx)), y: Math.min(1, Math.max(0, fy)) });
             }}
             onPointerUp={(e) => { e.stopPropagation(); cropDrag.current = null; }}
             onPointerCancel={() => { cropDrag.current = null; }} />
      )}
      {crop && (
        <div className="iv-poster iv-cropbar" onClick={(e) => e.stopPropagation()} onPointerDown={(e) => e.stopPropagation()}>
          <button className="iv-cropbtn yes" onClick={saveCrop} disabled={cropSaving || !square}
                  title={t("save")} aria-label={t("save")}>
            {cropSaving ? <span className="mv-ring" aria-hidden /> : <Icon name="tick" size={22} className="" />}
          </button>
          <button className="iv-cropbtn no" onClick={() => setCrop(null)} disabled={cropSaving}
                  title={t("cancel")} aria-label={t("cancel")}>
            <Icon name="close" size={22} className="" />
          </button>
        </div>
      )}
      {!crop && index > 0 && (
        <button className="iv-nav prev" title={t("ig_prev")} onClick={(e) => { e.stopPropagation(); go(-1); }}>‹</button>
      )}
      {!crop && index < list.length - 1 && (
        <button className="iv-nav next" title={t("ig_next")} onClick={(e) => { e.stopPropagation(); go(1); }}>›</button>
      )}
    </div>
  );
}

function fmtSize(n: number): string {
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)} GB`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(n / 1e3))} KB`;
}
