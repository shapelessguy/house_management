import { PointerEvent, ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { api, PrepFolder, PrepFolders } from "./api";
import { useBackToClose } from "./backClose";
import { useT } from "./i18n";
import { NativeShare, send, useNative } from "./native";
import { Icon } from "./panels/icons";

const IMAGES = ":images";
const DOCUMENTS = ":documents";
type Area = typeof IMAGES | typeof DOCUMENTS;
const LAST = (area: Area) => `share_last${area}`;

const mayAdd = (level: string | undefined) => level === "add" || level === "manage";

const params = new URLSearchParams(window.location.search);
/** /ui/?share=<id>&n=<count> is the Android shell's share window
 *  (ShareActivity): only this picker, over the app the files come from.
 *
 *  Where the files sent from the phone's share sheet go (the shell's
 *  Outbox.kt holds them until this says). Pictures and videos may go to
 *  Images or Documents, anything else only to Documents; only into a folder
 *  the user may add to (folder_access: the server checks it again on every
 *  upload). Encrypted folders are left out: what goes in there is encrypted
 *  by the browser first, and these files would go in plain.
 *
 *  Two ways out: Upload, or Cancel (also Back, or a tap beside the sheet),
 *  which drops the files as if they had never been shared. */
export const isShareWindow = params.has("share");

/** The share window's page: the picker for its one share, which the shell
 *  is still copying at first (then "Getting N files ready…"). Every way
 *  out closes the window (Bridge: share.go / share.cancel); a window closed
 *  any other way drops its files too (ShareActivity). */
export function ShareWindow() {
  const { t, tn } = useT();
  const share = useNative<NativeShare>("share");
  const id = params.get("share") ?? "";
  const n = Number(params.get("n")) || 1;
  const batch = share?.pending.find((p) => p.id === id);
  const cancel = () => send("share.cancel", { id });
  if (!batch) return (
    <Sheet onClose={cancel} top={
      <header className="share-head">
        <h4>{t("share_title")}</h4>
        <p className="share-what">{tn("share_preparing", n)}</p>
      </header>
    }>
        <div className="share-wait"><span className="share-spinner" /></div>
        <footer className="share-foot">
          <div className="share-minor">
            <button type="button" className="share-cancel" onClick={cancel}>{t("share_cancel")}</button>
          </div>
        </footer>
    </Sheet>
  );
  return <Picker batch={batch} onCancel={cancel} />;
}

function Picker({ batch, onCancel }: { batch: NativeShare["pending"][number]; onCancel: () => void }) {
  const { t, tn } = useT();
  useBackToClose(onCancel);
  const [area, setArea] = useState<Area>(() =>
    batch.media && localStorage.getItem("share_area") === IMAGES ? IMAGES : DOCUMENTS);
  const [lists, setLists] = useState<Partial<Record<Area, PrepFolders | null>>>({});
  const [folder, setFolder] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [naming, setNaming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Which of the two libraries this user has at all (space in them, /api/me);
  // only those are offered. Files that are not all pictures go to Documents only.
  const [may, setMay] = useState<{ images: boolean; documents: boolean } | null>(null);

  const load = (a: Area) =>
    api.prepFolders(a).then((l) => { setLists((x) => ({ ...x, [a]: l })); return l; },
      (e) => { setLists((x) => ({ ...x, [a]: null })); if (a === area) setError(String(e?.message ?? e)); return null; });

  useEffect(() => {
    api.me().then((me) => ({ images: batch.media && !!me.permissions?.images, documents: !!me.permissions?.documents }),
      () => ({ images: batch.media, documents: true }))  // not known: offer both, the server still decides
      .then((m) => {
        setMay(m);
        if (m.documents) load(DOCUMENTS);
        if (m.images) load(IMAGES);
        if (!m.documents && m.images) setArea(IMAGES);
        else if (m.documents && !m.images) setArea(DOCUMENTS);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const list = lists[area];
  // The switch, only when both are there (Images may still fail to load).
  const imagesOk = !!may?.images && !!may.documents && lists[IMAGES] !== null;

  // Folders inside an encrypted one (or one itself): not offered.
  const folders = useMemo(() => {
    if (!list) return [];
    const vaults = list.folders.filter((x) => x.vault).map((x) => x.path);
    return list.folders.filter((x) => !vaults.some((v) => x.path === v || x.path.startsWith(v + "/")));
  }, [list]);
  const byPath = useMemo(() => new Map(folders.map((x) => [x.path, x])), [folders]);

  // The top the user sees: in Documents their own folder (Documents/<user>,
  // the only one they have there), shown as "Documents" itself; in Images
  // the library's top.
  const root = area === DOCUMENTS
    ? folders.find((x) => !x.path.includes("/") && x.access?.level === "manage")?.path ?? null
    : "";
  const inRoot = (p: string) => root !== null && (root === "" || p === root || p.startsWith(root + "/"));

  // Where to start: the last folder used there, if still there and open to
  // this user; in Documents else their own folder (the top is nobody's).
  useEffect(() => {
    if (!list || folder !== null) return;
    const last = localStorage.getItem(LAST(area));
    if (last !== null && inRoot(last) && (last === "" ? mayAdd(list.top?.level) : mayAdd(byPath.get(last)?.access?.level))) {
      setFolder(last);
    } else {
      setFolder(root ?? "");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [list, area, folder, folders, byPath, root]);

  const here = folder ?? "";
  const level = here === "" ? list?.top?.level : byPath.get(here)?.access?.level;
  const children: PrepFolder[] = folders
    .filter((x) => x.path.slice(0, x.path.lastIndexOf("/") === -1 ? 0 : x.path.lastIndexOf("/")) === here
      && x.path !== here)
    .sort((a, b) => a.name.localeCompare(b.name));
  // The path below the root: what the bar shows and Back climbs.
  const base = root ?? "";
  const rel = here === base ? "" : base ? here.slice(base.length + 1) : here;
  const crumbs = rel ? rel.split("/") : [];
  const to = (parts: string[]) => setFolder([base, ...parts].filter(Boolean).join("/"));

  const switchTo = (a: Area) => {
    if (a === area) return;
    setArea(a);
    setFolder(null);
    setError(null);
    setNaming(null);
  };

  const go = () => {
    localStorage.setItem(LAST(area), here);
    if (batch.media) localStorage.setItem("share_area", area);
    send("share.go", { id: batch.id, area, folder: here });
  };

  const makeFolder = async () => {
    const name = naming?.trim();
    if (!name) return;
    setBusy(true);
    try {
      const made = await api.prepMkdir(area, here, name);
      await load(area);
      setFolder(made.new_path);
      setNaming(null);
      setError(null);
    } catch (e) {
      setError(String((e as Error)?.message ?? e));
    } finally {
      setBusy(false);
    }
  };

  const libName = area === IMAGES ? t("share_images") : t("share_documents");
  const hereName = crumbs.length ? crumbs[crumbs.length - 1] : libName;
  // Neither library is this user's: nowhere to put the files.
  if (may && !may.images && !may.documents) return (
    <Sheet onClose={onCancel} top={
      <header className="share-head">
        <h4>{t("share_title")}</h4>
        <p className="share-what">{tn("share_files", batch.count)} · {size(batch.bytes)}</p>
      </header>
    }>
      <p className="share-note share-nowhere">{batch.media ? t("share_nowhere_media") : t("share_nowhere_docs")}</p>
      <footer className="share-foot">
        <div className="share-minor">
          <button type="button" className="share-cancel" onClick={onCancel}>{t("close")}</button>
        </div>
      </footer>
    </Sheet>
  );
  return (
    <Sheet onClose={onCancel} top={<>
        <header className="share-head">
          <h4>{t("share_title")}</h4>
          <p className="share-what">
            {tn("share_files", batch.count)} · {size(batch.bytes)}
            <span>{batch.names.join(", ")}{batch.count > batch.names.length ? ", …" : ""}</span>
          </p>
        </header>

        {imagesOk && (
          <div className="share-seg" role="tablist">
            {([IMAGES, DOCUMENTS] as Area[]).map((a) => (
              <button key={a} type="button" role="tab" aria-selected={a === area}
                      className={a === area ? "on" : ""} onClick={() => switchTo(a)}>
                {a === IMAGES ? t("share_images") : t("share_documents")}
              </button>
            ))}
          </div>
        )}

        <nav className="share-path">
          <button type="button" className="share-back" disabled={!crumbs.length} aria-label={t("share_up")}
                  onClick={() => to(crumbs.slice(0, -1))}>
            <Icon name="left" size={18} className="" />
          </button>
          <span className="share-crumbs">
            <button type="button" className={crumbs.length ? "" : "here"} onClick={() => to([])}>{libName}</button>
            {crumbs.map((c, i) => (
              <span key={i}>
                <Icon name="right" size={12} className="share-sep" />
                <button type="button" className={i === crumbs.length - 1 ? "here" : ""}
                        onClick={() => to(crumbs.slice(0, i + 1))}>{c}</button>
              </span>
            ))}
          </span>
        </nav>
    </>}>

        <ul className="share-folders">
          {list === undefined && <li className="share-note">…</li>}
          {list && children.length === 0 && <li className="share-note">{t("share_empty")}</li>}
          {children.map((c) => (
            <li key={c.path}>
              <button type="button" onClick={() => setFolder(c.path)}>
                <Icon name="folder" size={20} className="share-ico" />
                <span className="share-name">{c.name}</span>
                {!mayAdd(c.access?.level) && <Icon name="lock" size={14} className="share-lock" />}
                <Icon name="right" size={16} className="share-chev" />
              </button>
            </li>
          ))}
          {mayAdd(level) && (naming !== null ? (
            <li>
              <form className="share-new" onSubmit={(e) => { e.preventDefault(); makeFolder(); }}>
                <Icon name="folderPlus" size={20} className="share-ico" />
                <input autoFocus value={naming} placeholder={t("share_folder_name")}
                       onChange={(e) => setNaming(e.target.value)} />
                <button type="submit" className="share-make" disabled={busy || !naming.trim()}>{t("share_make")}</button>
                <button type="button" className="share-x" aria-label={t("close")} onClick={() => setNaming(null)}>
                  <Icon name="close" size={16} className="" />
                </button>
              </form>
            </li>
          ) : (
            <li>
              <button type="button" className="share-add" onClick={() => setNaming("")}>
                <Icon name="folderPlus" size={20} className="share-ico" />
                <span className="share-name">{t("share_new_folder")}</span>
              </button>
            </li>
          ))}
        </ul>

        {list && !mayAdd(level) && <p className="share-note">{t("share_no_rights")}</p>}
        {error && <p className="share-error">{error}</p>}

        <footer className="share-foot">
          <button type="button" className="share-go" disabled={!list || folder === null || !mayAdd(level)} onClick={go}>
            <Icon name="upload" size={18} className="" />
            <span>{t("share_here_to", { folder: hereName })}</span>
          </button>
          <div className="share-minor">
            <button type="button" className="share-cancel" onClick={onCancel}>{t("share_cancel")}</button>
          </div>
        </footer>
    </Sheet>
  );
}

/** The bottom sheet both screens of the share window are: 80% of the
 *  screen, dragged down by its top (the grip, the title, the switch and the
 *  path) to close -- past a third of the way, or flicked. A drag that
 *  started on a button there does not also press it. */
function Sheet({ onClose, top, children }: { onClose: () => void; top: ReactNode; children: ReactNode }) {
  const [dy, setDy] = useState(0);
  const [leaving, setLeaving] = useState(false);
  const sheet = useRef<HTMLDivElement>(null);
  const drag = useRef<{ y: number; t: number; on: boolean; id: number } | null>(null);
  const dragged = useRef(false);

  const close = () => {
    setLeaving(true);
    setDy(sheet.current?.offsetHeight ?? 800);
    setTimeout(onClose, 180);
  };
  const down = (e: PointerEvent) => {
    if (leaving || (e.pointerType === "mouse" && e.button !== 0)) return;
    drag.current = { y: e.clientY, t: e.timeStamp, on: false, id: e.pointerId };
    dragged.current = false;
  };
  const move = (e: PointerEvent) => {
    const d = drag.current;
    if (!d || d.id !== e.pointerId) return;
    const dist = e.clientY - d.y;
    if (!d.on) {
      if (dist < 8) return;
      d.on = true;
      dragged.current = true;
      (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    }
    setDy(Math.max(0, dist));
  };
  const up = (e: PointerEvent) => {
    const d = drag.current;
    drag.current = null;
    if (!d || !d.on) return;
    const dist = Math.max(0, e.clientY - d.y);
    const speed = dist / Math.max(1, e.timeStamp - d.t);   // px per ms
    const h = sheet.current?.offsetHeight ?? 600;
    if (dist > h / 3 || (speed > 0.6 && dist > 40)) close(); else setDy(0);
  };

  const h = sheet.current?.offsetHeight ?? 600;
  const moving = drag.current?.on;
  return (
    <div className="modal-backdrop share-target" onClick={close}
         style={{ background: `rgba(0, 0, 0, ${0.45 * (1 - Math.min(1, dy / h))})` }}>
      <div ref={sheet} className="share-sheet" onClick={(e) => e.stopPropagation()}
           style={{ transform: dy ? `translateY(${dy}px)` : undefined,
                    transition: moving ? "none" : "transform 0.18s ease-out" }}>
        <div className="share-top" onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}
             onClickCapture={(e) => { if (dragged.current) { e.stopPropagation(); e.preventDefault(); dragged.current = false; } }}>
          <div className="share-grip" aria-hidden="true" />
          {top}
        </div>
        {children}
      </div>
    </div>
  );
}

/** A size for people: "67 KB", "1.4 GB". */
export function size(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let v = bytes / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ${units[i]}`;
}
