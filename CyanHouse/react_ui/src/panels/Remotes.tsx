import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { useT } from "../i18n";
import { Icon, IconName } from "./icons";

/** The Controls panel's REMOTES tab: pick a virtual remote, use it. The TV's
 *  keys go to CyanManager's TV service (TV_KEY, over the network: the TV has
 *  to be on). More remotes join REMOTES. */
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
  exit: <path d="M6 6l12 12M18 6 6 18" />,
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

export function Remotes({ onStatus }: { onStatus: (s: string) => void }) {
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
      {remote === "tv" && <TvRemote onStatus={onStatus} />}
    </div>
  );
}

function TvRemote({ onStatus }: { onStatus: (s: string) => void }) {
  const { t } = useT();
  const timer = useRef<number>();
  const stop = () => {
    window.clearTimeout(timer.current);
    window.clearInterval(timer.current);
  };
  useEffect(() => stop, []);

  const send = (key: string) =>
    api.controlFn("TV_KEY", { key }).catch((e) => onStatus(`${t("controls_remote_failed")}: ${e?.message ?? e}`));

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
        <button aria-label="Menu" {...press("KEY_MENU")}><Glyph g="menu" /></button>
        <button aria-label="Mute" {...press("KEY_MUTE")}><Glyph g="mute" /></button>
        <button aria-label="Home" {...press("KEY_HOME")}><Glyph g="home" /></button>
      </div>
      <div className="tv-row">
        <button aria-label="Back" {...press("KEY_RETURNS")}><Glyph g="back" /></button>
        <span />
        <button aria-label="Exit" {...press("KEY_EXIT")}><Glyph g="exit" /></button>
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
