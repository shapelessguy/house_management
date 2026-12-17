import { useEffect, useRef, useState } from "react";
import { api, ControlsInfo } from "../api";
import { useT } from "../i18n";
import { Icon, IconName } from "./icons";

/** The Controls panel's REMOTES tab: pick a virtual remote, use it. The TV's
 *  keys go to CyanManager's TV service (TV_KEY, TV_SOURCE: over the network, the
 *  TV has to be on); its power is the PC tab's TV ON/OFF (the IR too). More
 *  remotes join REMOTES. */
type RemoteId = "tv";
const REMOTES: { id: RemoteId; icon: IconName; label: string }[] = [{ id: "tv", icon: "tv", label: "TV" }];
const REMOTE_KEY = "controls.remote";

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
};
const Glyph = ({ g }: { g: string }) => (
  <svg viewBox="0 0 24 24" width={22} height={22} fill="none" stroke="currentColor" strokeWidth="2"
       strokeLinecap="round" strokeLinejoin="round" aria-hidden>{GLYPH[g]}</svg>
);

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

export function Remotes({ info, onStatus }: Props) {
  const [remote, setRemoteState] = useState<RemoteId>(loadRemote);
  const setRemote = (r: RemoteId) => {
    setRemoteState(r);
    try {
      localStorage.setItem(REMOTE_KEY, r);
    } catch {
      /* ignore */
    }
  };
  return (
    <div className="remotes">
      <div className="remote-pick">
        {REMOTES.map((r) => (
          <button key={r.id} className={r.id === remote ? "active" : ""} onClick={() => setRemote(r.id)}>
            <Icon name={r.icon} size={18} className="" /> {r.label}
          </button>
        ))}
      </div>
      {remote === "tv" && <TvRemote info={info} onStatus={onStatus} />}
    </div>
  );
}

function TvRemote({ info, onStatus }: Props) {
  const { t } = useT();
  const [inputs, setInputs] = useState(false);
  const tv = info.tv;
  const on = tv?.state === "on";
  const timer = useRef<number>();
  const stop = () => {
    window.clearTimeout(timer.current);
    window.clearInterval(timer.current);
  };
  useEffect(() => stop, []);

  const failed = (e: unknown) => onStatus(`${t("controls_remote_failed")}: ${(e as Error)?.message ?? e}`);
  const send = (key: string) => api.controlFn("TV_KEY", { key }).catch(failed);
  // As the PC tab's TV ON/OFF: through CyanManager when it sees the TV, else the IR.
  const power = () => api.controlRoom("tv", "power").catch(failed);
  const pick = (id: string) => {
    setInputs(false);
    api.controlFn("TV_SOURCE", { source: id }).catch(failed);
  };

  // A key: one press. Held ones repeat while held (a keyboard press arrives as a click, detail 0).
  const press = (key: string, held = false) =>
    held
      ? {
          onPointerDown: (e: React.PointerEvent<HTMLButtonElement>) => {
            if (e.button !== 0) return;
            e.currentTarget.setPointerCapture(e.pointerId);
            stop();
            send(key);
            timer.current = window.setTimeout(() => {
              timer.current = window.setInterval(() => send(key), HOLD_REPEAT_MS);
            }, HOLD_DELAY_MS);
          },
          onPointerUp: stop,
          onPointerCancel: stop,
          onLostPointerCapture: stop,
          onClick: (e: React.MouseEvent) => e.detail === 0 && send(key),
          onContextMenu: (e: React.MouseEvent) => e.preventDefault(),
        }
      : { onClick: () => send(key) };

  return (
    <div className="tv-remote">
      <div className="tv-row">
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
    </div>
  );
}
