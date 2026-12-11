import { useEffect, useMemo, useState } from "react";
import { api, PrepFolder, PrepFolders } from "./api";
import { useBackToClose } from "./backClose";
import { useT } from "./i18n";
import { inShell, NativeShare, send, useNative } from "./native";
import { Icon } from "./panels/icons";

const IMAGES = ":images";
const DOCUMENTS = ":documents";
type Area = typeof IMAGES | typeof DOCUMENTS;
const LAST = (area: Area) => `share_last${area}`;

const mayAdd = (level: string | undefined) => level === "add" || level === "manage";

/** Where the files sent from the phone's share sheet go (the shell's
 *  Outbox.kt holds them until this says). Pictures and videos may go to
 *  Images or Documents, anything else only to Documents; only into a folder
 *  the user may add to (folder_access: the server checks it again on every
 *  upload). Encrypted folders are left out: what goes in there is encrypted
 *  by the browser first, and these files would go in plain.
 *
 *  "Later" puts the question away until the app is opened again (or
 *  Settings' "Choose"); "Don't send" drops the files. */
export function ShareTarget() {
  const share = useNative<NativeShare>("share");
  const [later, setLater] = useState<Set<string>>(new Set());
  // Settings' "Choose": everything put away comes back.
  useEffect(() => {
    const again = () => setLater(new Set());
    window.addEventListener("cyan-share-again", again);
    return () => window.removeEventListener("cyan-share-again", again);
  }, []);
  if (!inShell || !share) return null;
  const batch = share.pending.find((p) => !later.has(p.id));
  if (!batch) return null;
  return <Picker key={batch.id} batch={batch} onLater={() => setLater(new Set([...later, batch.id]))} />;
}

const params = new URLSearchParams(window.location.search);
/** /ui/?share=<id>&n=<count> is the Android shell's share window
 *  (ShareActivity): only this picker, over the app the files come from. */
export const isShareWindow = params.has("share");

/** The share window's page: the picker for its one share, which the shell
 *  is still copying at first (then "Getting N files ready…"). Every way
 *  out closes the window (Bridge: share.go / share.cancel / share.close). */
export function ShareWindow() {
  const { t, tn } = useT();
  const share = useNative<NativeShare>("share");
  const id = params.get("share") ?? "";
  const n = Number(params.get("n")) || 1;
  const batch = share?.pending.find((p) => p.id === id);
  const later = () => send("share.close");
  if (!batch) return (
    <div className="modal-backdrop share-target" onClick={later}>
      <div className="share-sheet" onClick={(e) => e.stopPropagation()}>
        <div className="share-grip" aria-hidden="true" />
        <header className="share-head">
          <h4>{t("share_title")}</h4>
          <p className="share-what">{tn("share_preparing", n)}</p>
        </header>
        <div className="share-wait"><span className="share-spinner" /></div>
      </div>
    </div>
  );
  return <Picker batch={batch} onLater={later} />;
}

/** Settings' way back to the shares put off with "Later". */
export function showSharesAgain() {
  window.dispatchEvent(new Event("cyan-share-again"));
}

function Picker({ batch, onLater }: { batch: NativeShare["pending"][number]; onLater: () => void }) {
  const { t, tn } = useT();
  useBackToClose(onLater);
  const [area, setArea] = useState<Area>(() =>
    batch.media && localStorage.getItem("share_area") === IMAGES ? IMAGES : DOCUMENTS);
  const [lists, setLists] = useState<Partial<Record<Area, PrepFolders | null>>>({});
  const [folder, setFolder] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [naming, setNaming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = (a: Area) =>
    api.prepFolders(a).then((l) => { setLists((x) => ({ ...x, [a]: l })); return l; },
      (e) => { setLists((x) => ({ ...x, [a]: null })); if (a === area) setError(String(e?.message ?? e)); return null; });

  // Both libraries, once: Images may not be this user's at all (then it is not offered).
  useEffect(() => {
    load(DOCUMENTS);
    if (batch.media) load(IMAGES);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const list = lists[area];
  const imagesOk = batch.media && lists[IMAGES] !== null;

  // Folders inside an encrypted one (or one itself): not offered.
  const folders = useMemo(() => {
    if (!list) return [];
    const vaults = list.folders.filter((x) => x.vault).map((x) => x.path);
    return list.folders.filter((x) => !vaults.some((v) => x.path === v || x.path.startsWith(v + "/")));
  }, [list]);
  const byPath = useMemo(() => new Map(folders.map((x) => [x.path, x])), [folders]);

  // Where to start: the last folder used there, if still there and open to
  // this user; in Documents else their own folder (the top is nobody's).
  useEffect(() => {
    if (!list || folder !== null) return;
    const last = localStorage.getItem(LAST(area));
    if (last !== null && (last === "" ? mayAdd(list.top?.level) : mayAdd(byPath.get(last)?.access?.level))) {
      setFolder(last);
    } else if (area === DOCUMENTS) {
      setFolder(folders.find((x) => !x.path.includes("/") && x.access?.level === "manage")?.path ?? "");
    } else {
      setFolder("");
    }
  }, [list, area, folder, folders, byPath]);

  const here = folder ?? "";
  const level = here === "" ? list?.top?.level : byPath.get(here)?.access?.level;
  const children: PrepFolder[] = folders
    .filter((x) => x.path.slice(0, x.path.lastIndexOf("/") === -1 ? 0 : x.path.lastIndexOf("/")) === here
      && x.path !== here)
    .sort((a, b) => a.name.localeCompare(b.name));
  const crumbs = here ? here.split("/") : [];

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
  return (
    <div className="modal-backdrop share-target" onClick={onLater}>
      <div className="share-sheet" onClick={(e) => e.stopPropagation()}>
        <div className="share-grip" aria-hidden="true" />
        <header className="share-head">
          <h4>{t("share_title")}</h4>
          <p className="share-what">
            {tn("share_files", batch.count)} · {size(batch.bytes)}
            <span>{batch.names.join(", ")}{batch.count > batch.names.length ? ", …" : ""}</span>
          </p>
        </header>
        {batch.error && <p className="share-error">{t("share_refused", { detail: batch.error })}</p>}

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
          <button type="button" className="share-back" disabled={!here} aria-label={t("share_up")}
                  onClick={() => setFolder(crumbs.slice(0, -1).join("/"))}>
            <Icon name="left" size={18} className="" />
          </button>
          <span className="share-crumbs">
            <button type="button" onClick={() => setFolder("")}>{libName}</button>
            {crumbs.map((c, i) => (
              <span key={i}>
                <Icon name="right" size={12} className="share-sep" />
                <button type="button" className={i === crumbs.length - 1 ? "here" : ""}
                        onClick={() => setFolder(crumbs.slice(0, i + 1).join("/"))}>{c}</button>
              </span>
            ))}
          </span>
        </nav>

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
            <button type="button" className="share-cancel" onClick={() => send("share.cancel", { id: batch.id })}>
              {t("share_cancel")}
            </button>
            <button type="button" onClick={onLater}>{t("share_later")}</button>
          </div>
        </footer>
      </div>
    </div>
  );
}

function size(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let v = bytes / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ${units[i]}`;
}
