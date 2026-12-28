import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import DOMPurify from "dompurify";
import { marked } from "marked";
import { api, AssistantChat, follow } from "../api";
import { useBackToClose } from "../backClose";
import { Key, useT } from "../i18n";
import { inShell } from "../native";
import { serverText } from "../serverText";
import { Icon } from "./icons";

/** Shorter than this is a tap, not a message. */
const MIN_MS = 400;
/** A recording stops, and goes, by itself: the server takes 1 MB. */
const MAX_MS = 3 * 60 * 1000;
const BITS = 24000;
const MIMES = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"];

const html = (text: string) =>
  DOMPurify.sanitize(marked.parse(text, { async: false, breaks: true }) as string, { FORBID_TAGS: ["img", "style"] });

/** The microphone while a button is held: start() on press, stop(true) sends what was said. */
function useRecorder(onAudio: (audio: Blob) => void, onProblem: (key: Key) => void) {
  const [recording, setRecording] = useState(false);
  // The press going on: a release before the microphone is open (its permission asked) ends it too.
  const press = useRef<{ stop: (send: boolean) => void } | null>(null);
  const latest = useRef({ onAudio, onProblem });
  latest.current = { onAudio, onProblem };

  const start = async () => {
    if (press.current) return;
    let over = false;
    const me = { stop: (_send: boolean) => { over = true; press.current = null; } };
    press.current = me;
    let stream: MediaStream;
    try {
      if (!navigator.mediaDevices || !window.MediaRecorder) throw new Error("no microphone here");
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      if (press.current === me) press.current = null;
      latest.current.onProblem(inShell ? "voice_no_mic_app" : "voice_no_mic");
      return;
    }
    const release = () => stream.getTracks().forEach((tr) => tr.stop());
    if (over) return release();
    const mimeType = MIMES.find((m) => MediaRecorder.isTypeSupported(m));
    const rec = new MediaRecorder(stream, { mimeType, audioBitsPerSecond: BITS });
    const chunks: Blob[] = [];
    const began = Date.now();
    let send = false;
    rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    rec.onstop = () => {
      release();
      if (!send) return;
      if (Date.now() - began < MIN_MS) latest.current.onProblem("voice_hold");
      else latest.current.onAudio(new Blob(chunks, { type: rec.mimeType || mimeType }));
    };
    const timer = window.setTimeout(() => me.stop(true), MAX_MS);
    me.stop = (s) => {
      if (press.current !== me) return;
      press.current = null;
      window.clearTimeout(timer);
      send = s;
      setRecording(false);
      rec.stop();
    };
    rec.start();
    setRecording(true);
  };
  const stop = (send: boolean) => press.current?.stop(send);
  useEffect(() => () => press.current?.stop(false), []);
  return { recording, start, stop };
}

/** The chat with Claude (api/services/assistant.py): hold the microphone and talk, or type.
 *  Over the page on a desktop, the whole screen on a phone. */
export function VoiceChat({ onClose }: { onClose: () => void }) {
  const { t } = useT();
  useBackToClose(onClose);
  const [chat, setChat] = useState<AssistantChat | null>(null);
  const [text, setText] = useState("");
  const [problem, setProblem] = useState("");
  const [sending, setSending] = useState(false);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const ctl = new AbortController();
    follow<AssistantChat>("/api/assistant", (c) => { setChat(c); setProblem(""); }, ctl.signal, 25,
      () => setProblem(t("connecting")));
    return () => ctl.abort();
  }, []);

  const busy = sending || !chat || !!chat.phase;
  const send = async (what: () => Promise<unknown>) => {
    setSending(true);
    setProblem("");
    try {
      await what();
      return true;
    } catch (e) {
      setProblem(String(e));
      return false;
    } finally {
      setSending(false);
    }
  };
  const { recording, start, stop } = useRecorder(
    (audio) => send(() => api.assistantAudio(audio)),
    (key) => setProblem(t(key)));
  const sendText = async () => {
    const said = text.trim();
    if (said && !busy && await send(() => api.assistantText(said))) setText("");
  };

  const count = chat?.messages.length ?? 0;
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [count, chat?.phase, problem]);

  const status = recording ? t("voice_recording")
    : sending || chat?.phase === "hearing" ? t("voice_hearing")
    : chat?.phase === "thinking" ? t("voice_thinking") : "";
  const error = problem || serverText(chat?.error ?? "");

  return createPortal(
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal voice-chat" role="dialog" aria-label="Claude" onClick={(e) => e.stopPropagation()}>
        <div className="fin-sheet-head">
          <h4>Claude</h4>
          <button className="ghost icon-only" title={t("voice_new")} aria-label={t("voice_new")}
                  disabled={busy || count === 0} onClick={() => send(api.assistantNew)}>
            <Icon name="plus" size={16} className="" />
          </button>
          <button className="ghost icon-only" title={t("close")} aria-label={t("close")} onClick={onClose}>
            <Icon name="close" size={16} className="" />
          </button>
        </div>
        <div className="voice-log">
          {chat && count === 0 && !status && <p className="muted small voice-empty">{t("voice_empty")}</p>}
          {chat?.messages.map((m, i) => m.role === "user"
            ? <div key={i} className="voice-msg user">{m.text}</div>
            : <div key={i} className="voice-msg" dangerouslySetInnerHTML={{ __html: html(m.text) }} />)}
          {error && <p className="error small">{error}</p>}
          <div ref={end} />
        </div>
        <p className="muted small voice-status" aria-live="polite">{status || " "}</p>
        <form className="voice-bar" onSubmit={(e) => { e.preventDefault(); sendText(); }}>
          <input value={text} placeholder={t("voice_type")} aria-label={t("voice_type")}
                 onChange={(e) => setText(e.target.value)} />
          {text.trim()
            ? <button type="submit" className="voice-key" disabled={busy} title={t("voice_send")} aria-label={t("voice_send")}>
                <Icon name="send" size={22} className="" />
              </button>
            : <button type="button" className={"voice-key" + (recording ? " on" : "")} disabled={busy}
                      title={t("voice_hold")} aria-label={t("voice_hold")}
                      onPointerDown={(e) => {
                        if (e.button !== 0) return;
                        e.currentTarget.setPointerCapture(e.pointerId);
                        setProblem("");
                        start();
                      }}
                      onPointerUp={() => stop(true)}
                      onPointerCancel={() => stop(false)}
                      onContextMenu={(e) => e.preventDefault()}>
                <Icon name="mic" size={22} className="" />
              </button>}
        </form>
      </div>
    </div>,
    document.body,
  );
}
