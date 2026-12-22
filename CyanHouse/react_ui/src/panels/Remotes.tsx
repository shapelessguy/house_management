import { useEffect, useRef, useState } from "react";
import { api, ControlsInfo } from "../api";
import { Key, useT } from "../i18n";
import { Icon, IconName } from "./icons";

/** The Controls panel's REMOTES tab: pick a virtual remote, use it. The TV's
 *  keys go to CyanManager's TV service (TV_KEY, TV_SOURCE: over the network, the
 *  TV has to be on); its power is the PC tab's TV ON/OFF (the IR too). The others
 *  are IR remotes (IR_REMOTES): their keys are the room commands the GROW and
 *  AUDIO tabs send, through the main ESP32 (api/services/room.py). */
type RemoteId = "tv" | "top" | "fan" | "audio";
const REMOTES: { id: RemoteId; icon: IconName; label: Key }[] = [
  { id: "tv", icon: "tv", label: "remote_tv" },
  { id: "top", icon: "bulb", label: "remote_top" },
  { id: "fan", icon: "fan", label: "remote_fan" },
  { id: "audio", icon: "speaker", label: "remote_audio" },
];

/** An IR remote's key: a room command, drawn as a glyph or a short text. */
type IrKey = { cmd: string; label: string; glyph?: string; text?: string; color?: string; hold?: boolean };
type Rocker = { up: string; down: string; label: React.ReactNode };
/** Rows of round keys (null: an empty place), then optionally two rockers with keys between them,
 *  or a row of one rocker and two keys (line: the rocker first, then the keys). */
type IrSpec = { topic: string; rows: (IrKey | null)[][]; left?: Rocker; middle?: IrKey[]; right?: Rocker;
                line?: { rocker: Rocker; keys: [IrKey, IrKey] } };
const RED = "#e5484d";
const GREEN = "#46a758";
const IR_REMOTES: Record<Exclude<RemoteId, "tv">, IrSpec> = {
  top: {
    topic: "top",
    rows: [[{ cmd: "w", label: "Power", glyph: "power", color: RED }, { cmd: "rgb", label: "RGB", text: "RGB" },
            { cmd: "heart", label: "Heart", glyph: "heart", color: "#d6409f" }]],
    left: { up: "bright+", down: "bright-", label: <Glyph g="sun" size={16} /> },
    middle: [{ cmd: "col_loop", label: "Colour loop", glyph: "loop" }, { cmd: "col_change", label: "Colour change", glyph: "palette" }],
    right: { up: "cold+", down: "cold-", label: "COLD" },
  },
  fan: {
    topic: "fan",
    rows: [[{ cmd: "off", label: "Off", glyph: "power", color: RED }, { cmd: "swing", label: "Swing", glyph: "swing" },
            { cmd: "on", label: "On", glyph: "power", color: GREEN }],
           [{ cmd: "mode", label: "Mode", glyph: "wind" }, null, { cmd: "timer", label: "Timer", glyph: "timer" }]],
  },
  audio: {
    topic: "audio",
    rows: [[{ cmd: "on/off", label: "Power", glyph: "power", color: RED }, { cmd: "mute", label: "Mute", glyph: "mute" },
            { cmd: "input", label: "Input", glyph: "input" }]],
    line: { rocker: { up: "vol+", down: "vol-", label: <Icon name="speaker" size={16} className="" /> },
            keys: [{ cmd: "level", label: "Level", text: "LEVEL" }, { cmd: "effect", label: "Effect", text: "EFFECT" }] },
  },
};
const REMOTE_KEY = "controls.remote";
/** A swipe this far across the remote (and mostly sideways) goes to the next or previous one. */
const SWIPE_PX = 50;

/** Held arrows, volume and channel repeat: first after HOLD_DELAY_MS, then every HOLD_REPEAT_MS. */
const HOLD_DELAY_MS = 500;
const HOLD_REPEAT_MS = 150;

// The remote's own symbols, drawn like icons.tsx's (24×24, stroked).
const GLYPH: Record<string, JSX.Element> = {
  menu: <path d="M5 7h14M5 12h14M5 17h14" />,
  mute: <><path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4Z" /><path d="m16 9.5 5 5M21 9.5l-5 5" /></>,
  home: <><path d="M3 11.5 12 4l9 7.5" /><path d="M5.5 9.5V20h13V9.5" /></>,
  back: <path d="M9 14 4 9l5-5M4 9h10.5a5.5 5.5 0 0 1 0 11H11" />,
  power: <path d="M12 3v8M7.5 6.5a7 7 0 1 0 9 0" />,
  input: <><rect x="3" y="5" width="18" height="12" rx="2" /><path d="M8 21h8M12 9v5M9.5 11.5 12 14l2.5-2.5" /></>,
  up: <path d="m6 15 6-6 6 6" />,
  down: <path d="m6 9 6 6 6-6" />,
  left: <path d="m15 6-6 6 6 6" />,
  right: <path d="m9 6 6 6-6 6" />,
  heart: <path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10Z" />,
  sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></>,
  loop: <><path d="M4 12a8 8 0 0 1 14-5.3L20 9M20 4v5h-5" /><path d="M20 12a8 8 0 0 1-14 5.3L4 15M4 20v-5h5" /></>,
  palette: <><path d="M12 3a9 9 0 1 0 0 18c1.2 0 1.8-.8 1.8-1.7 0-1.1-.9-1.5-.9-2.5 0-.9.7-1.6 1.6-1.6H17a4 4 0 0 0 4-4c0-4.5-4-8.2-9-8.2Z" /><circle cx="7.5" cy="11" r="1" /><circle cx="10" cy="7" r="1" /><circle cx="15" cy="7.5" r="1" /></>,
  swing: <path d="M4 12h16M7 8l-3 4 3 4M17 8l3 4-3 4" />,
  wind: <path d="M3 8h10a3 3 0 1 0-3-3M3 12h15a3 3 0 1 1-3 3M3 16h7" />,
  timer: <><circle cx="12" cy="13" r="8" /><path d="M12 9v4l2.5 2.5M9 2h6" /></>,
};
function Glyph({ g, size = 22 }: { g: string; size?: number }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="2"
         strokeLinecap="round" strokeLinejoin="round" aria-hidden>{GLYPH[g]}</svg>
  );
}

/** A key's handlers: one press, or (held) repeating while held -- first after HOLD_DELAY_MS,
 *  then every HOLD_REPEAT_MS. A keyboard press arrives as a click, detail 0. */
function useKeys(send: (cmd: string) => void) {
  const timer = useRef<number>();
  const stop = () => {
    window.clearTimeout(timer.current);
    window.clearInterval(timer.current);
  };
  useEffect(() => stop, []);
  return (cmd: string, held = false) =>
    held
      ? {
          onPointerDown: (e: React.PointerEvent<HTMLButtonElement>) => {
            if (e.button !== 0) return;
            e.currentTarget.setPointerCapture(e.pointerId);
            stop();
            send(cmd);
            timer.current = window.setTimeout(() => {
              timer.current = window.setInterval(() => send(cmd), HOLD_REPEAT_MS);
            }, HOLD_DELAY_MS);
          },
          onPointerUp: stop,
          onPointerCancel: stop,
          onLostPointerCapture: stop,
          onClick: (e: React.MouseEvent) => e.detail === 0 && send(cmd),
          onContextMenu: (e: React.MouseEvent) => e.preventDefault(),
        }
      : { onClick: () => send(cmd) };
}

function loadRemote(): RemoteId {
  try {
    const s = localStorage.getItem(REMOTE_KEY);
    if (s && REMOTES.some((r) => r.id === s)) return s as RemoteId;
  } catch {
    /* ignore */
  }
  return "tv";
}

type Props = { info: ControlsInfo; onStatus: (s: string) => void };

/** `steady` (the desktop board, where the remote is centred in its card): the remote sits in a
 *  frame as tall as the tallest one, so switching to one of another height leaves its arrows put. */
export function Remotes({ info, onStatus, steady = false }: Props & { steady?: boolean }) {
  const { t } = useT();
  const [remote, setRemoteState] = useState<RemoteId>(loadRemote);
  const setRemote = (r: RemoteId) => {
    setRemoteState(r);
    try {
      localStorage.setItem(REMOTE_KEY, r);
    } catch {
      /* ignore */
    }
  };
  // The next or previous remote, round: the header's arrows, or a swipe across the remote.
  const at = REMOTES.findIndex((r) => r.id === remote);
  const step = (d: number) => setRemote(REMOTES[(at + d + REMOTES.length) % REMOTES.length].id);
  const swipe = useRef<{ x: number; y: number } | null>(null);
  const r = REMOTES[at];
  const body = (id: RemoteId) => id === "tv" ? <TvRemote info={info} onStatus={onStatus} />
    : <IrRemote key={id} spec={IR_REMOTES[id]} onStatus={onStatus} />;
  const head = (
    <div className="remote-head">
      <button className="remote-arrow" aria-label={t("remote_previous")} onClick={() => step(-1)}><Glyph g="left" /></button>
      <div className="remote-name">
        <span><Icon name={r.icon} size={16} className="" /> {t(r.label)}</span>
        <span className="remote-dots" aria-hidden>
          {REMOTES.map((o) => <i key={o.id} className={o.id === remote ? "on" : ""} />)}
        </span>
      </div>
      <button className="remote-arrow" aria-label={t("remote_next")} onClick={() => step(1)}><Glyph g="right" /></button>
    </div>
  );
  return (
    <div className="remotes">
      <div className={steady ? "remote-stack ctl-fit" : "remote-stack"}>
      {/* The others, unseen, in the same place: the frame takes the tallest's height. */}
      {steady && REMOTES.filter((o) => o.id !== remote).map((o) => (
        <div key={o.id} className="tv-remote remote-ghost" aria-hidden>{head}{body(o.id)}</div>
      ))}
      <div
        className={steady ? "tv-remote" : "tv-remote ctl-fit"}
        onTouchStart={(e) => (swipe.current = { x: e.touches[0].clientX, y: e.touches[0].clientY })}
        onTouchEnd={(e) => {
          const s = swipe.current;
          swipe.current = null;
          if (!s) return;
          const dx = e.changedTouches[0].clientX - s.x, dy = e.changedTouches[0].clientY - s.y;
          if (Math.abs(dx) > SWIPE_PX && Math.abs(dx) > 2 * Math.abs(dy)) step(dx < 0 ? 1 : -1);
        }}
      >
        {head}
        {body(remote)}
      </div>
      </div>
    </div>
  );
}

function TvRemote({ info, onStatus }: Props) {
  const { t } = useT();
  const [inputs, setInputs] = useState(false);
  const tv = info.tv;
  const on = tv?.state === "on";
  const failed = (e: unknown) => onStatus(`${t("controls_remote_failed")}: ${(e as Error)?.message ?? e}`);
  const send = (key: string) => api.controlFn("TV_KEY", { key }).catch(failed);
  // As the PC tab's TV ON/OFF: through CyanManager when it sees the TV, else the IR.
  const power = () => api.controlRoom("tv", "power").catch(failed);
  const pick = (id: string) => {
    setInputs(false);
    api.controlFn("TV_SOURCE", { source: id }).catch(failed);
  };

  const press = useKeys(send);

  return (
    <>
      <div className="tv-row tv-top">
        <button className={"tv-power" + (on ? " on" : "")} aria-label="Power" aria-pressed={on} onClick={power}>
          <Glyph g="power" />
        </button>
        <button aria-label="Mute" {...press("KEY_MUTE")}><Glyph g="mute" /></button>
        <button aria-label="Input" aria-expanded={inputs} onClick={() => setInputs((v) => !v)}>
          <Glyph g="input" />
        </button>
        {/* The inputs: over the remote, below this row; a tap elsewhere closes them. */}
        {inputs && <div className="tv-inputs-back" onClick={() => setInputs(false)} />}
        {inputs && (
          <div className="tv-inputs" role="menu">
            {tv?.sources?.length
              ? tv.sources.map((s) => (
                  <button key={s.id} role="menuitem" className={s.name === tv.source || s.id === tv.source ? "active" : ""}
                          onClick={() => pick(s.id)}>{s.name}</button>
                ))
              : <span className="muted small">{t("controls_remote_no_inputs")}</span>}
          </div>
        )}
      </div>
      <div className="tv-row">
        <button aria-label="Menu" {...press("KEY_MENU")}><Glyph g="menu" /></button>
        <button aria-label="Back" {...press("KEY_RETURNS")}><Glyph g="back" /></button>
        <button aria-label="Home" {...press("KEY_HOME")}><Glyph g="home" /></button>
      </div>
      <div className="tv-main">
        <div className="tv-rocker">
          <button aria-label="Volume up" {...press("KEY_VOLUMEUP", true)}>+</button>
          <span className="tv-rocker-lbl"><Icon name="speaker" size={16} className="" /></span>
          <button aria-label="Volume down" {...press("KEY_VOLUMEDOWN", true)}>−</button>
        </div>
        <div className="tv-dpad">
          <button className="up" aria-label="Up" {...press("KEY_UP", true)}><Glyph g="up" /></button>
          <button className="left" aria-label="Left" {...press("KEY_LEFT", true)}><Glyph g="left" /></button>
          <button className="ok" {...press("KEY_OK")}>OK</button>
          <button className="right" aria-label="Right" {...press("KEY_RIGHT", true)}><Glyph g="right" /></button>
          <button className="down" aria-label="Down" {...press("KEY_DOWN", true)}><Glyph g="down" /></button>
        </div>
        <div className="tv-rocker">
          <button aria-label="Channel up" {...press("KEY_CHANNELUP", true)}>+</button>
          <span className="tv-rocker-lbl">CH</span>
          <button aria-label="Channel down" {...press("KEY_CHANNELDOWN", true)}>−</button>
        </div>
      </div>
    </>
  );
}

/** An IR remote (IR_REMOTES): its keys are room commands, sent as the GROW/AUDIO tabs' buttons. */
function IrRemote({ spec, onStatus }: { spec: IrSpec; onStatus: (s: string) => void }) {
  const { t } = useT();
  const send = (cmd: string) =>
    api.controlRoom(spec.topic, cmd).catch((e) => onStatus(`${t("controls_remote_failed")}: ${e?.message ?? e}`));
  const press = useKeys(send);
  const key = (k: IrKey) => (
    <button key={k.cmd} aria-label={k.label} title={k.label} style={k.color ? { color: k.color } : undefined}
            className={k.text ? "tv-text" : ""} {...press(k.cmd, k.hold)}>
      {k.glyph ? <Glyph g={k.glyph} /> : k.text}
    </button>
  );
  const rocker = (r?: Rocker) =>
    r ? (
      <div className="tv-rocker">
        <button aria-label="+" {...press(r.up, true)}>+</button>
        <span className="tv-rocker-lbl">{r.label}</span>
        <button aria-label="−" {...press(r.down, true)}>−</button>
      </div>
    ) : <span />;
  return (
    <>
      {spec.rows.map((row, i) => (
        <div key={i} className="tv-row">{row.map((k, j) => (k ? key(k) : <span key={`_${j}`} />))}</div>
      ))}
      {(spec.left || spec.right || spec.middle) && (
        <div className="tv-main">
          {rocker(spec.left)}
          <div className="ir-middle">{spec.middle?.map(key)}</div>
          {rocker(spec.right)}
        </div>
      )}
      {spec.line && (
        <div className="ir-line">
          {rocker(spec.line.rocker)}
          {spec.line.keys.map(key)}
        </div>
      )}
    </>
  );
}
