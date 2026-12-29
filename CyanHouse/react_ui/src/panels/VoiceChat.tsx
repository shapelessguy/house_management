import { Fragment, useEffect, useId, useRef, useState } from "react";
import DOMPurify from "dompurify";
import { marked } from "marked";
import { api, AssistantChange, AssistantChat, AssistantMemory, follow } from "../api";
import { useBackToClose } from "../backClose";
import { readCookie, writeCookie } from "../cookies";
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

const TITLE: Record<AssistantChange["what"], [Key, Key]> = {
  payment: ["chg_payment_new", "chg_payment_edit"],
  appointment: ["chg_appointment_new", "chg_appointment_edit"],
  table_day: ["chg_table_day", "chg_table_day"],
  shopping: ["chg_shopping_new", "chg_shopping_edit"],
  expense: ["chg_expense_new", "chg_expense_edit"],
  dish: ["chg_dish_new", "chg_dish_edit"],
};
const FIELD: Record<string, Key> = {
  date: "chg_f_date", amount: "chg_f_amount", from: "chg_f_from", to: "chg_f_to", reason: "chg_f_reason", tags: "chg_f_tags",
  title: "chg_f_title", end_date: "chg_f_end_date", time: "chg_f_time", all_day: "chg_f_all_day", calendar: "chg_f_calendar",
  shared: "chg_f_shared", description: "chg_f_description", repeats: "chg_f_repeats", until: "chg_f_until", alarm_min: "chg_f_alarm_min",
  items: "chg_f_items", apartment: "chg_f_apartment", bought: "chg_f_bought", paid_by: "chg_f_paid_by", total: "chg_f_total",
  name: "chg_f_name", category: "chg_f_category", rating: "chg_f_rating", prep_min: "chg_f_prep_min", cook_min: "chg_f_cook_min",
  total_min: "chg_f_total_min", difficulty: "chg_f_difficulty", instructions: "chg_f_instructions",
};
const STATE: Partial<Record<AssistantChange["state"], Key>> = {
  saving: "chg_saving", saved: "chg_saved", cancelled: "chg_cancelled", replaced: "chg_replaced", failed: "chg_failed",
};

const MEMORY: Record<AssistantMemory["memory"], Key> = { add: "chg_mem_add", edit: "chg_mem_edit", remove: "chg_mem_remove" };

/** What Claude prepared, as it will be saved, with Confirm and Cancel while it waits. */
function ChangeCard({ c, busy, onDecide }: { c: AssistantChange; busy: boolean; onDecide: (confirm: boolean) => void }) {
  const { t } = useT();
  const say = (v: string | number | boolean | null | undefined) =>
    typeof v === "boolean" ? t(v ? "chg_yes" : "chg_no") : v == null || v === "" ? "–" : String(v);
  const state = STATE[c.state];
  return (
    <div className={"voice-change " + c.state}>
      <b>{t(TITLE[c.what][c.edit ? 1 : 0])}</b>
      {c.about && <div className="muted small">{c.about}</div>}
      <dl>
        {c.fields.map((f, i) => (
          <div key={i}>
            <dt>{f.text ?? (f.name && FIELD[f.name] ? t(FIELD[f.name]) : f.name)}</dt>
            <dd>{"before" in f && <><s>{say(f.before)}</s>{" → "}</>}{say(f.after)}</dd>
          </div>))}
      </dl>
      {c.series && <div className="small">{t("chg_series")}</div>}
      {c.shared && <div className="small">{t("chg_shared")}</div>}
      {c.state === "waiting"
        ? <div className="voice-change-keys">
            <button className="ghost" disabled={busy} onClick={() => onDecide(false)}>{t("cancel")}</button>
            <button className="active" disabled={busy} onClick={() => onDecide(true)}>{t("confirm")}</button>
          </div>
        : state && <div className="voice-change-state small">{t(state)}{c.error && ": " + serverText(c.error)}</div>}
    </div>
  );
}

/** The language the transcription is told to expect: "" finds out by itself. */
type Lang = "" | "it" | "en" | "de";
const LANGS: Lang[] = ["", "it", "en", "de"];
const LANG_NAME = { it: "Italiano", en: "English", de: "Deutsch" };
const LANG_COOKIE = "voice_lang";

const FLAG = {
  it: <><path fill="#009246" d="M0 0h8v16H0z" /><path fill="#fff" d="M8 0h8v16H8z" /><path fill="#ce2b37" d="M16 0h8v16h-8z" /></>,
  en: <><path fill="#012169" d="M0 0h24v16H0z" /><path stroke="#fff" strokeWidth="3.2" d="m0 0 24 16M24 0 0 16" />
        <path stroke="#c8102e" strokeWidth="1.3" d="m0 0 24 16M24 0 0 16" /><path stroke="#fff" strokeWidth="5.4" d="M12 0v16M0 8h24" />
        <path stroke="#c8102e" strokeWidth="3.2" d="M12 0v16M0 8h24" /></>,
  de: <><path fill="#1a1a1a" d="M0 0h24v5.33H0z" /><path fill="#d00" d="M0 5.33h24v5.34H0z" /><path fill="#ffce00" d="M0 10.67h24V16H0z" /></>,
};

/** Drawn, not emoji: Windows has none for flags. "": a slice of each. */
function Flag({ lang }: { lang: Lang }) {
  const id = useId();
  return (
    <svg className="voice-flag" viewBox="0 0 24 16" aria-hidden>
      {lang ? FLAG[lang] : <>
        <clipPath id={id + "a"}><path d="M0 0h10L6 16H0z" /></clipPath>
        <clipPath id={id + "b"}><path d="M10 0h8l-4 16H6z" /></clipPath>
        <clipPath id={id + "c"}><path d="M18 0h6v16H14z" /></clipPath>
        <g clipPath={`url(#${id}a)`}>{FLAG.it}</g>
        <g clipPath={`url(#${id}b)`}>{FLAG.en}</g>
        <g clipPath={`url(#${id}c)`}>{FLAG.de}</g>
      </>}
    </svg>
  );
}

function LangPick({ lang, onPick }: { lang: Lang; onPick: (l: Lang) => void }) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  const name = (l: Lang) => (l ? LANG_NAME[l] : t("voice_lang_any"));
  return (
    <div className="voice-lang" ref={box}>
      <button className="voice-head-btn" title={`${t("voice_lang")}: ${name(lang)}`} aria-label={`${t("voice_lang")}: ${name(lang)}`}
              aria-expanded={open} onClick={() => setOpen(!open)}><Flag lang={lang} /></button>
      {open && (
        <div className="voice-lang-menu">
          {LANGS.map((l) => (
            <button key={l} className={l === lang ? "on" : ""} aria-pressed={l === lang}
                    onClick={() => { onPick(l); setOpen(false); }}><Flag lang={l} />{name(l)}</button>))}
        </div>)}
    </div>
  );
}

/** The chat with Claude (api/services/assistant.py): hold the microphone and talk, or type.
 *  A page of its own: two clicks on the Controls icon (App.tsx); Back, or any icon, leaves it. */
export function VoiceChat({ onClose }: { onClose: () => void }) {
  const { t } = useT();
  useBackToClose(onClose);
  const [chat, setChat] = useState<AssistantChat | null>(null);
  const [text, setText] = useState("");
  const [problem, setProblem] = useState("");
  const [sending, setSending] = useState(false);
  const [lang, setLang] = useState<Lang>(() => LANGS.find((l) => l === readCookie(LANG_COOKIE)) ?? "");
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
    (audio) => send(() => api.assistantAudio(audio, lang)),
    (key) => setProblem(t(key)));
  const sendText = async () => {
    const said = text.trim();
    if (said && !busy && await send(() => api.assistantText(said))) setText("");
  };

  const count = chat?.messages.length ?? 0;
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [count, chat?.phase, problem]);

  // Transcribing turns cyan, Claude thinking orange.
  const wait = recording ? null : sending || chat?.phase === "hearing" ? "hearing" : chat?.phase ?? null;
  const error = problem || serverText(chat?.error ?? "");

  return (
    <div className="voice-chat">
      <div className="fin-sheet-head">
        <h4>Claude</h4>
        <LangPick lang={lang} onPick={(l) => { setLang(l); writeCookie(LANG_COOKIE, l); }} />
        <button className="voice-head-btn" title={t("voice_new")} aria-label={t("voice_new")}
                disabled={busy || count === 0} onClick={() => send(api.assistantNew)}>
          <Icon name="compose" size={22} className="" />
        </button>
      </div>
      <div className="voice-log">
        {chat && count === 0 && !recording && !wait && <p className="muted small voice-empty">{t("voice_empty")}</p>}
        {chat?.messages.map((m, i) => m.role === "change"
          ? <ChangeCard key={m.id} c={m} busy={sending} onDecide={(yes) => send(() => api.assistantDecide(m.id, yes))} />
          : m.role === "user"
          ? <div key={i} className="voice-msg user">{m.text}</div>
          : <Fragment key={i}>
              <div className="voice-msg" dangerouslySetInnerHTML={{ __html: html(m.text) }} />
              {m.memory?.map((x, k) => (
                <div key={k} className="voice-memory muted small">
                  {t(MEMORY[x.memory])}: {x.was && <s>{x.was}</s>}{x.was && x.text && " → "}{x.text}
                </div>))}
              {m.opened?.map((path) => (
                <div key={path} className="voice-memory muted small">{t("voice_opened")}: {path}</div>))}
            </Fragment>)}
        {error && <p className="error small">{error}</p>}
        <div ref={end} />
      </div>
      <div className="muted small voice-status" aria-live="polite">
        {recording && t("voice_recording")}
        {wait && <span className={"voice-spin " + wait} role="img"
                       aria-label={t(wait === "hearing" ? "voice_hearing" : "voice_thinking")} />}
      </div>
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
  );
}
