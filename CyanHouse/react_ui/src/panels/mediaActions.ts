/** The picture viewer's Download and Share, in a browser and in CyanShell.
 *
 *  Download: in a browser it is a plain link (the server answers with
 *  "attachment") and the file lands in the browser's Downloads. In CyanShell
 *  the app fetches it itself into /storage/emulated/0/CyanhouseImages.
 *
 *  Share: the system's own share panel, with the file itself (a link to
 *  CyanHouse would need a login). CyanShell downloads it and opens Android's
 *  panel. A browser fetches it and calls navigator.share -- which it only
 *  allows for ~5 s after a tap; a file that took longer turns the button into
 *  "Ready: tap to share", and that second tap opens the panel. */
import { useEffect, useRef, useState } from "react";
import { inShell, send, useNative } from "../native";

/** What the shell says about one of its downloads (Bridge "media"). */
interface NativeMedia {
  type: "media";
  id: string;
  op: "save" | "share";
  got: number;
  total: number;        // -1: unknown
  state: "running" | "done" | "error";
  error?: string;
}

/** Whether this CyanShell build has media.save / media.share (an older one
 *  says nothing: its Download stays the WebView's own, its Share is hidden). */
interface NativeCaps { type: "caps"; media?: boolean }

export type MediaState =
  | { kind: "idle" }
  | { kind: "loading"; op: "save" | "share"; p: number | null }   // 0..1, null: unknown
  | { kind: "ready"; file: File }                                  // browser share, second tap
  | { kind: "note"; text: string; bad?: boolean };

/** Whether this browser can hand files to the system's share panel. */
const browserShares = (() => {
  try {
    return typeof navigator.canShare === "function" &&
      navigator.canShare({ files: [new File([""], "x.jpg", { type: "image/jpeg" })] });
  } catch {
    return false;
  }
})();

async function fetchBlob(url: string, signal: AbortSignal, onP: (p: number | null) => void): Promise<Blob> {
  const r = await fetch(url, { signal, credentials: "same-origin" });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const total = Number(r.headers.get("Content-Length")) || 0;
  const type = r.headers.get("Content-Type") || "";
  if (!r.body) return r.blob();
  const reader = r.body.getReader();
  const parts: BlobPart[] = [];
  let got = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value);
    got += value.length;
    onP(total ? got / total : null);
  }
  return new Blob(parts, { type });
}

let seq = 0;

/** `url` downloads the file as it is ("/api/prep/raw?..."), `name` is what
 *  it is called. Everything resets when `url` changes (the next picture). */
export function useMediaActions(url: string, name: string, texts: { saved: string; failed: string; tooBig: string }) {
  const [state, setState] = useState<MediaState>({ kind: "idle" });
  const caps = useNative<NativeCaps>("caps");
  const native = useNative<NativeMedia>("media");
  const shellMedia = inShell && !!caps?.media;
  const job = useRef<string | null>(null);
  const abort = useRef<AbortController | null>(null);

  useEffect(() => {
    setState({ kind: "idle" });
    job.current = null;
    return () => { abort.current?.abort(); abort.current = null; };
  }, [url]);

  // A short note goes away by itself.
  useEffect(() => {
    if (state.kind !== "note") return;
    const id = setTimeout(() => setState({ kind: "idle" }), 3500);
    return () => clearTimeout(id);
  }, [state]);

  // The shell's progress on our job.
  useEffect(() => {
    if (!native || native.id !== job.current) return;
    if (native.state === "running") {
      setState({ kind: "loading", op: native.op, p: native.total > 0 ? native.got / native.total : null });
    } else {
      job.current = null;
      setState(native.state === "error"
        ? { kind: "note", text: native.error || texts.failed, bad: true }
        : native.op === "save" ? { kind: "note", text: texts.saved } : { kind: "idle" });
    }
  }, [native]); // eslint-disable-line react-hooks/exhaustive-deps

  const shellJob = (op: "save" | "share") => {
    const id = `m${Date.now()}-${++seq}`;
    job.current = id;
    setState({ kind: "loading", op, p: 0 });
    send(`media.${op}`, { id, url, name });
  };

  /** From the download link's click: true when the shell takes it (the link
   *  must then do nothing). */
  const download = (): boolean => {
    if (!shellMedia) return false;
    if (state.kind !== "loading") shellJob("save");
    return true;
  };

  const share = async () => {
    if (state.kind === "loading") return;
    if (shellMedia) { shellJob("share"); return; }
    let file: File;
    if (state.kind === "ready") {
      file = state.file;
    } else {
      const ctl = new AbortController();
      abort.current = ctl;
      setState({ kind: "loading", op: "share", p: 0 });
      try {
        const blob = await fetchBlob(url, ctl.signal, (p) => setState({ kind: "loading", op: "share", p }));
        file = new File([blob], name, { type: blob.type || "application/octet-stream" });
      } catch (e) {
        if (ctl.signal.aborted) return;
        setState({ kind: "note", text: texts.failed, bad: true });
        return;
      }
      // The tap is too long ago: the browser would refuse; a second tap will do.
      const ua = (navigator as Navigator & { userActivation?: { isActive: boolean } }).userActivation;
      if (ua && !ua.isActive) { setState({ kind: "ready", file }); return; }
    }
    try {
      await navigator.share({ files: [file] });
      setState({ kind: "idle" });
    } catch (e) {
      const n = (e as DOMException)?.name;
      if (n === "NotAllowedError" && state.kind !== "ready") setState({ kind: "ready", file });
      else if (n === "AbortError") setState({ kind: "idle" });     // the panel was closed
      // Chrome on Android refuses big files (a long video) even on a fresh tap.
      else setState({ kind: "note", text: texts.tooBig, bad: true });
    }
  };

  return { state, download, share, canShare: shellMedia || (!inShell && browserShares) };
}
