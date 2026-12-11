import { useEffect, useState } from "react";
import { api, BinKind, DocBin, DocBinItem } from "../api";
import { fmtSize } from "./StagingView";
import { docType } from "./ImageGallery";
import { Icon } from "./icons";
import { useT } from "../i18n";
import { useBackToClose } from "../backClose";

/** Documents' bin (api/services/doc_bin.py): what was deleted from the
 *  user's folder -- in the tab, on the drive or by the phone's sync --
 *  grouped by when it went, newest first. Each thing can be put back where
 *  it was or deleted for good (a second tap); a group goes by itself after
 *  the server's days. A centred card on a computer, the whole screen on a
 *  phone. */
export function BinDialog({ kind = "documents", onClose }: {
  /** Which bin: Documents' (the user's own) or Images' (what they deleted there). */
  kind?: BinKind;
  /** `changed`: something was put back, so the listing is out of date. */
  onClose: (changed: boolean) => void;
}) {
  const { t, tn, lang } = useT();
  const [bin, setBin] = useState<DocBin | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [changed, setChanged] = useState(false);
  // The delete-for-good button waiting for its second tap: "batch|path", "*" the whole bin.
  const [armed, setArmed] = useState("");

  const close = () => !busy && onClose(changed);
  useBackToClose(close);
  const load = () => api.docBin(kind).then(setBin).catch((e) => setError(String(e).replace(/^Error:\s*/, "")));
  useEffect(() => { load(); }, []);
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [busy, changed]);

  const run = async (fn: () => Promise<unknown>, restores = false) => {
    setBusy(true);
    setError("");
    setArmed("");
    try {
      await fn();
      if (restores) setChanged(true);
    } catch (e) {
      setError(String(e).replace(/^Error:\s*/, ""));
    }
    setBusy(false);
    load();
  };
  const forGood = (key: string, fn: () => Promise<unknown>) => (armed === key ? run(fn) : setArmed(key));

  /** "Today, 11:27", "Yesterday, 09:02", "Mon 7 Dec, 18:40". */
  const when = (secs: number) => {
    const d = new Date(secs * 1000);
    const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 86400000);
    const time = d.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" });
    const day = days === 0 ? t("bin_today") : days === 1 ? t("bin_yesterday")
      : d.toLocaleDateString(lang, { weekday: "short", day: "numeric", month: "short" });
    return `${day}, ${time}`;
  };
  const daysLeft = (expires: number) => Math.max(0, Math.ceil((expires * 1000 - Date.now()) / 86400000));
  const count = bin?.batches.reduce((n, b) => n + b.items.length, 0) ?? 0;

  const row = (id: string, i: DocBinItem) => {
    const key = id + "|" + i.path;
    const slash = i.path.lastIndexOf("/");
    const name = i.path.slice(slash + 1);
    const where = slash > 0 ? i.path.slice(0, slash) : "";
    const type = i.is_dir ? null : docType(name);
    return (
      <li key={i.path} className="bin-row">
        <span className={"bin-type" + (type ? " tone-" + type.tone : "")} aria-hidden>
          {type ? <span className="ig-docext">{type.ext.slice(0, 4)}</span> : "📁"}
        </span>
        <span className="bin-text">
          <span className="bin-name" title={i.path}>{name}</span>
          <span className="bin-sub">
            {[where, i.is_dir ? tn("mv_files", i.files) : "", fmtSize(i.size)].filter(Boolean).join(" · ")}
            {!i.back && <span className="bin-taken"> · {t("bin_name_taken")}</span>}
          </span>
        </span>
        <button className="ghost bin-icon" disabled={busy} title={t("bin_restore")} aria-label={t("bin_restore")}
                onClick={() => run(() => api.docBinRestore(id, i.path, kind), true)}>
          <Icon name="restore" size={18} className="" />
        </button>
        <button className={"ghost bin-icon bin-del" + (armed === key ? " armed" : "")} disabled={busy}
                title={armed === key ? t("bin_sure") : t("bin_delete")} aria-label={t("bin_delete")}
                onClick={() => forGood(key, () => api.docBinDelete(id, i.path, kind))}>
          <Icon name="trash" size={18} className="" />
          {armed === key && <span>{t("bin_sure")}</span>}
        </button>
      </li>
    );
  };

  return (
    <div className="bin-backdrop" onClick={close}>
      <div className="bin-sheet" role="dialog" aria-modal aria-label={t("bin_title")}
           onClick={(e) => {
             e.stopPropagation();
             // A tap anywhere but a delete button calls its "Sure?" off.
             if (!(e.target as HTMLElement).closest(".bin-del, .bin-emptybtn")) setArmed("");
           }}>
        <header className="bin-top">
          <span className="bin-heading">
            <h2>{t("bin_title")}</h2>
            {bin && count > 0 && <span className="bin-summary">{tn("bin_items", count)} · {fmtSize(bin.size)}</span>}
          </span>
          <button className="ghost bin-icon" title={t("close")} aria-label={t("close")} onClick={close}>
            <Icon name="close" size={18} className="" />
          </button>
        </header>
        <p className="bin-note">{t(kind === "images" ? "bin_note_images" : "bin_note", { days: bin?.days ?? 90 })}</p>

        <div className="bin-list">
          {bin && !bin.batches.length && (
            <div className="bin-none">
              <Icon name="trash" size={36} className="" />
              <span>{t("bin_empty_now")}</span>
            </div>
          )}
          {bin?.batches.map((b) => (
            <section key={b.id} className="bin-group">
              <div className="bin-ghead">
                <span className="bin-when">{when(b.at)}</span>
                <span className="bin-left">{tn("bin_days_left", daysLeft(b.expires))}</span>
                {b.items.length > 1 && (
                  <button className="bin-link" disabled={busy} onClick={() => run(() => api.docBinRestore(b.id, undefined, kind), true)}>
                    <Icon name="restore" size={14} className="" />{t("bin_restore_all")}
                  </button>
                )}
              </div>
              <ul>{b.items.map((i) => row(b.id, i))}</ul>
            </section>
          ))}
        </div>

        {error && <p className="error small bin-error">{error}</p>}
        {bin && bin.batches.length > 0 && (
          <footer className="bin-foot">
            <button className={"bin-emptybtn" + (armed === "*" ? " armed" : "")} disabled={busy}
                    onClick={() => forGood("*", () => api.docBinEmpty(kind))}>
              <Icon name="trash" size={16} className="" />
              {armed === "*" ? t("bin_empty_sure") : t("bin_empty")}
            </button>
          </footer>
        )}
      </div>
    </div>
  );
}
