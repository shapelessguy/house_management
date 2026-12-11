import { useEffect, useState } from "react";
import { api, DocBin } from "../api";
import { fmtSize } from "./StagingView";
import { useT } from "../i18n";

/** Documents' bin (api/services/doc_bin.py): what was deleted from the
 *  user's folder -- in the tab, on the drive or by the phone's sync -- in
 *  batches of what went together, newest first. Each thing can be put back
 *  where it was or deleted for good; a batch goes for good by itself after
 *  the server's days. Deleting for good asks a second click. */
export function BinDialog({ onClose }: {
  /** `changed`: something was put back, so the listing is out of date. */
  onClose: (changed: boolean) => void;
}) {
  const { t, tn, lang } = useT();
  const [bin, setBin] = useState<DocBin | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [changed, setChanged] = useState(false);
  // The delete-for-good button waiting for its second click: "batch|path".
  const [armed, setArmed] = useState("");

  const load = () => api.docBin().then(setBin).catch((e) => setError(String(e).replace(/^Error:\s*/, "")));
  useEffect(() => { load(); }, []);
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose(changed);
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
  const forGood = (key: string, fn: () => Promise<unknown>) =>
    armed === key ? run(fn) : setArmed(key);

  const day = (secs: number) => new Date(secs * 1000).toLocaleDateString(lang);
  const when = (secs: number) => new Date(secs * 1000).toLocaleString(lang);

  return (
    <div className="cf-backdrop" onClick={() => !busy && onClose(changed)}>
      <div className="cf-dialog" role="dialog" aria-modal onClick={(e) => e.stopPropagation()}>
        <h2>{t("bin_title")}</h2>
        <p className="muted small">{t("bin_intro", { days: bin?.days ?? 90 })}</p>
        {bin && !bin.batches.length && <p className="muted">{t("bin_empty_now")}</p>}
        <ul className="cf-list">
          {bin?.batches.map((b) => (
            <li key={b.id} className="bin-batch">
              <div className="bin-head">
                <span>
                  <b>{when(b.at)}</b>
                  <span className="muted small"> · {tn("mv_files", b.files)}, {fmtSize(b.size)}
                    · {t("bin_until", { date: day(b.expires) })}</span>
                </span>
                {b.items.length > 1 && (
                  <span className="bin-acts">
                    <button className="ghost" disabled={busy} onClick={() => run(() => api.docBinRestore(b.id), true)}>
                      {t("bin_restore_all")}
                    </button>
                    <button className={"ghost bin-del" + (armed === b.id + "|" ? " armed" : "")} disabled={busy}
                            onClick={() => forGood(b.id + "|", () => api.docBinDelete(b.id))}>
                      {armed === b.id + "|" ? t("bin_sure") : t("bin_delete_all")}
                    </button>
                  </span>
                )}
              </div>
              {b.items.map((i) => {
                const key = b.id + "|" + i.path;
                return (
                  <div key={i.path} className="bin-item">
                    <span className="bin-name" title={i.path}>
                      {i.is_dir ? "📁 " : ""}{i.path}
                      <span className="muted small">
                        {" "}· {i.is_dir ? tn("mv_files", i.files) + ", " : ""}{fmtSize(i.size)}
                        {!i.back && ` · ${t("bin_taken")}`}
                      </span>
                    </span>
                    <span className="bin-acts">
                      <button className="ghost" disabled={busy}
                              onClick={() => run(() => api.docBinRestore(b.id, i.path), true)}>
                        {t("bin_restore")}
                      </button>
                      <button className={"ghost bin-del" + (armed === key ? " armed" : "")} disabled={busy}
                              onClick={() => forGood(key, () => api.docBinDelete(b.id, i.path))}>
                        {armed === key ? t("bin_sure") : t("bin_delete")}
                      </button>
                    </span>
                  </div>
                );
              })}
            </li>
          ))}
        </ul>
        {error && <p className="error small">{error}</p>}
        <div className="cf-actions">
          {bin && bin.batches.length > 0 && (
            <>
              <span className="muted small bin-total">{t("bin_total", { size: fmtSize(bin.size) })}</span>
              <button className={"ghost bin-del" + (armed === "*" ? " armed" : "")} disabled={busy}
                      onClick={() => forGood("*", () => api.docBinEmpty())}>
                {armed === "*" ? t("bin_sure") : t("bin_empty")}
              </button>
            </>
          )}
          <button className="cf-apply" disabled={busy} onClick={() => onClose(changed)}>{t("close")}</button>
        </div>
      </div>
    </div>
  );
}
