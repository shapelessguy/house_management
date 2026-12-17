import { useEffect, useRef, useState } from "react";
import { api, ControlsInfo, follow, Sensors } from "../api";
import { PcAudio, PcAudioState } from "../pcAudio";
import { Key, useT } from "../i18n";
import { inShell, NativePcAudio, send, useNative } from "../native";
import { MousePad } from "./MousePad";
import { Remotes } from "./Remotes";
import { useBackToClose } from "../backClose";
import { Icon, IconName, TINT } from "./icons";
import {
  ControlItem,
  ControlMode,
  MODE_CONFIGS,
  MODES,
  RED,
  SEPARATOR_BEFORE_ROW,
  VOLUME_ITEM,
  allItems,
} from "../controls";

const INFO_POLL_MS = 1000;
/** Holding the OS volume −/+ repeats its step: first after NUDGE_DELAY_MS,
 *  then every NUDGE_REPEAT_MS. */
const NUDGE_DELAY_MS = 1000;
const NUDGE_REPEAT_MS = 250;
const MODE_KEY = "cc.mode";
const ROW_SIZE = "minmax(52px, 88px)";

function loadMode(): ControlMode {
  try {
    const s = localStorage.getItem(MODE_KEY);
    if (s && (MODES as string[]).includes(s)) return s as ControlMode;
  } catch {
    /* private mode / disabled storage */
  }
  return "ALL";
}

/** The buttons' labels, by their English one in controls.ts (which stays
 *  their id: the ALL view de-duplicates by it). */
const BUTTON_KEYS: Record<string, Key> = {
  "UV OFF": "ctlbtn_uv_off",
  "UV AUTO": "ctlbtn_uv_auto",
  "UV ON": "ctlbtn_uv_on",
  "Top lights": "ctlbtn_top_lights",
  "PHONES": "ctlbtn_phones",
  "Speaker": "ctlbtn_speaker",
  "AUDIO PWR": "ctlbtn_audio_pwr",
  "Prev": "ctlbtn_prev",
  "PLAY": "ctlbtn_play",
  "Next": "ctlbtn_next",
  "Screens ON": "ctlbtn_screens_on",
  "TV ON/OFF": "ctlbtn_tv_on_off",
  "Screens OFF": "ctlbtn_screens_off",
  "Strips": "ctlbtn_strips",
  "Mousepad": "ctlbtn_mousepad",
  "Voices": "controls_mode_voices",
};

// The mode tabs' line icons and their colours (white on the active tab's
// red, styles.css): the emoji of MODE_ICON got lost on the red.
const MODE_LINE: Record<Exclude<ControlMode, "ALL">, [IconName, string]> = {
  REMOTES: ["remote", TINT.violet], GROW: ["sprout", TINT.green], PC: ["laptop", TINT.sky],
  MOUSE: ["mouse", TINT.amber],
};

const MODE_KEYS: Record<ControlMode, Key> = {
  ALL: "controls_mode_all", REMOTES: "controls_mode_remotes", GROW: "controls_mode_grow",
  PC: "controls_mode_pc", MOUSE: "controls_mode_mouse",
};

export function ControlsPanel() {
  const { t } = useT();
  const name = (it: ControlItem) =>
    it === VOLUME_ITEM || it.command === VOLUME_ITEM.command ? t("controls_os_volume")
      : it.label in BUTTON_KEYS ? t(BUTTON_KEYS[it.label]) : it.label;
  const [mode, setModeState] = useState<ControlMode>(loadMode);
  const setMode = (m: ControlMode) => {
    setModeState(m);
    try {
      localStorage.setItem(MODE_KEY, m);
    } catch {
      /* ignore */
    }
  };
  const [info, setInfo] = useState<ControlsInfo>({});
  const [status, setStatus] = useState<string>("");
  const draggingVol = useRef(false);
  const nudgeTimer = useRef<number>();
  const stopNudge = () => {
    window.clearTimeout(nudgeTimer.current);
    window.clearInterval(nudgeTimer.current);
  };
  useEffect(() => stopNudge, []);
  const statusTimer = useRef<number | undefined>(undefined);

  const flash = (msg: string) => {
    setStatus(msg);
    window.clearTimeout(statusTimer.current);
    statusTimer.current = window.setTimeout(() => setStatus(""), 2500);
  };

  // The OS volume and active audio device, followed: a held request that
  // comes back when they change (api/longpoll.py), not a poll a second.
  // Whether CyanManager answers (CyanHouse 502s /info when it can't); null
  // until the first answer.
  const [managerUp, setManagerUp] = useState<boolean | null>(null);
  // The room's sensors, from CyanHouse itself (on with the PC off too).
  const [sensors, setSensors] = useState<Sensors>({});
  // The desk strips' last on/off as CyanHouse sent it (IR: no real feedback); null: not known.
  const [stripsOn, setStripsOn] = useState<boolean | null>(null);
  useEffect(() => {
    const stop = new AbortController();
    follow<Sensors>("/api/controls/sensors", setSensors, stop.signal, 25, () => {});
    follow<{ on: boolean | null }>("/api/controls/strips", (s) => setStripsOn(s.on), stop.signal, 25, () => {});
    return () => stop.abort();
  }, []);
  useEffect(() => {
    const stop = new AbortController();
    follow<ControlsInfo>("/api/controls/info", (i) => {
      setManagerUp(true);
      if (!draggingVol.current) setInfo((p) => ({ ...p, ...i }));
    }, stop.signal, 25, () => setManagerUp(false));
    return () => stop.abort();
  }, []);

  // "PC audio": the PC's sound played here (pcAudio.ts), for as long as the
  // panel is open. In the Android shell the phone plays it instead, on with
  // the screen off until turned off here or in its notification.
  const [webPcAudio, setPcAudio] = useState<PcAudioState>({ on: false });
  const phonePcAudio = useNative<NativePcAudio>("pcaudio");
  const pcAudio: PcAudioState = !inShell ? webPcAudio
    : phonePcAudio?.on ? { on: true, connected: phonePcAudio.connected }
    : { on: false, error: (phonePcAudio?.error ?? undefined) as Key | undefined };
  const player = useRef<PcAudio>();
  useEffect(() => () => player.current?.stop(), []);
  const togglePcAudio = () => {
    if (inShell) {
      send("pcaudio", { on: !pcAudio.on });
      return;
    }
    if (pcAudio.on) {
      player.current?.stop();
      return;
    }
    player.current ??= new PcAudio(setPcAudio);
    player.current.start();
  };

  // Voices CyanManager offers right now: only refreshed while their panel (GROW's
  // Voices) is open; an unreachable backend/manager keeps the last known list.
  const [voices, setVoices] = useState<string[]>([]);
  const [voicesOpen, setVoicesOpen] = useState(false);
  useEffect(() => {
    if (!voicesOpen) return;
    let alive = true;
    const tick = () =>
      api
        .controlVoices()
        .then((v) => alive && setVoices(v))
        .catch(() => {});
    tick();
    const id = window.setInterval(tick, INFO_POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [voicesOpen]);

  const playVoice = async (name: string) => {
    try {
      await api.controlPlayVoice(name);
      flash(`✓ ${name}`);
    } catch {
      flash(`✕ ${name} failed`);
    }
  };

  const run = async (it: ControlItem, extra?: Record<string, unknown>) => {
    try {
      const res = it.room
        ? await api.controlRoom(it.topic, it.command, extra)
        : await api.controlFn(it.command, extra ?? (it.slider ? {} : undefined));
      if (res && (res.volume != null || res.device != null)) {
        setInfo((p) => ({ ...p, ...res }));
      }
      flash(extra ? `${name(it)}: ${Object.values(extra)[0]}` : `✓ ${name(it)}`);
    } catch {
      flash(t("controls_failed", { label: name(it) }));
    } finally {
      if (it.slider) draggingVol.current = false;
    }
  };

  const items = mode === "ALL" ? allItems() : mode === "MOUSE" || mode === "REMOTES" ? [] : MODE_CONFIGS[mode];
  // Rows at/after each separator shift down one grid row per separator to make room for it.
  const sepRows = (mode === "ALL" ? undefined : SEPARATOR_BEFORE_ROW[mode]) ?? [];
  const gridRowOf = (row: number) => row + 1 + sepRows.filter((s) => s <= row).length;
  // Per-mode views: each row of buttons between ROW_MIN and ROW_MAX high,
  // so they shrink to fit the screen before it has to scroll; a separator's
  // row only as high as its line.
  const sepGridRows = new Set(sepRows.map((s) => s + 1 + sepRows.filter((o) => o < s).length));
  const rowCount = items.reduce((m, it) => Math.max(m, it.row ?? 0), -1) + 1;
  const templateRows = mode === "ALL" || rowCount === 0 ? undefined
    : Array.from({ length: gridRowOf(rowCount - 1) }, (_, i) => (sepGridRows.has(i + 1) ? "auto" : ROW_SIZE)).join(" ");
  const device = info.device ?? "";
  const vol = info.volume ?? 0;
  // CyanManager's levels when it has them (0..steps), else 0..100 %
  const steps = info.steps || 100;
  const at = Math.round(vol * steps);

  // The OS volume card sits above the mode tabs, on screen whatever the mode.
  // Its −/+ just tell CyanManager to step the volume (VOLUME_DOWN/UP);
  // it picks the step and the new level comes back in its reply.
  const nudge = (command: "VOLUME_DOWN" | "VOLUME_UP") =>
    run({ ...VOLUME_ITEM, command, slider: false });
  // One step on press, then repeated while held (NUDGE_DELAY_MS, then
  // every NUDGE_REPEAT_MS).
  // A keyboard press (Enter/Space) arrives only as a click, detail 0.
  const hold = (command: "VOLUME_DOWN" | "VOLUME_UP") => ({
    onPointerDown: (e: React.PointerEvent<HTMLButtonElement>) => {
      if (e.button !== 0) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      stopNudge();
      nudge(command);
      nudgeTimer.current = window.setTimeout(() => {
        nudge(command);
        nudgeTimer.current = window.setInterval(() => nudge(command), NUDGE_REPEAT_MS);
      }, NUDGE_DELAY_MS);
    },
    onPointerUp: stopNudge,
    onPointerCancel: stopNudge,
    onLostPointerCapture: stopNudge,
    onClick: (e: React.MouseEvent) => {
      if (e.detail === 0) nudge(command);
    },
    onContextMenu: (e: React.MouseEvent) => e.preventDefault(),
  });
  const volumeCard = (
    <div className="ctl-slider">
      <label>
        {VOLUME_ITEM.icon} {t("controls_os_volume")}{device ? `: ${device}` : ""} · {info.steps ? `${at}/${steps}` : `${at}%`}
      </label>
      <div className="ctl-slider-row">
        <button
          className="ctl-nudge"
          aria-label={t("controls_volume_down")}
          {...hold("VOLUME_DOWN")}
        >
          −
        </button>
        <input
          type="range"
          min={0}
          max={steps}
          step={1}
          value={at}
          onPointerDown={() => (draggingVol.current = true)}
          onChange={(e) => setInfo((p) => ({ ...p, volume: +e.target.value / steps }))}
          onPointerUp={(e) =>
            run(VOLUME_ITEM, { slide_value: +(e.target as HTMLInputElement).value / steps })
          }
          onPointerCancel={() => (draggingVol.current = false)}
        />
        <button
          className="ctl-nudge"
          aria-label={t("controls_volume_up")}
          {...hold("VOLUME_UP")}
        >
          +
        </button>
      </div>
    </div>
  );

  return (
    <div className="panel controls">
      {/* The volume card and the tabs: on top, or the left column of a
          phone held sideways (styles.css). */}
      <div className="ctl-head">
      {volumeCard}
      <SensorsRow sensors={sensors} />
      <div className="ctl-modes">
        {/* One icon tab per mode. No ALL tab: ALL is simply "nothing selected" --
            click the selected tab again to deselect it and get back to everything. */}
        {MODES.filter((m) => m !== "ALL").map((m) => (
          <button
            key={m}
            className={m === mode ? "active" : ""}
            title={t(MODE_KEYS[m])}
            aria-label={t(MODE_KEYS[m])}
            onClick={() => setMode(m === mode ? "ALL" : m)}
          >
            <span className="ctl-mode-icon" style={{ color: MODE_LINE[m as keyof typeof MODE_LINE][1] }}>
              <Icon name={MODE_LINE[m as keyof typeof MODE_LINE][0]} size={20} className="" />
            </span>
          </button>
        ))}
      </div>
      {mode !== "MOUSE" && <p className="muted small ctl-status">{status || " "}</p>}
      </div>

      {/* Below the volume card and the tabs, which stay put: what scrolls,
          or, for the mouse, what fills the rest of the screen. */}
      <div className={"ctl-body" + (mode === "MOUSE" ? " fill" : "")}>
      <div className={"ctl-grid" + (mode === "ALL" ? " all" : "")} style={{ gridTemplateRows: templateRows }}>
        {sepRows.map((s) => (
          <hr
            key={s}
            className="ctl-sep"
            style={{ gridRow: s + 1 + sepRows.filter((o) => o < s).length, gridColumn: "1 / -1" }}
          />
        ))}
        {items.map((item) => {
          // A toggle: lit (true), dark (false) or not known (null: its press turns it on).
          const lit = item.toggle === "strips" ? stripsOn
            : item.toggle === "mousepad" ? (info.mousepad == null ? null : info.mousepad === "on") : null;
          const it: ControlItem = !item.toggle ? item
            : lit ? { ...item, command: item.off ?? item.command }
            : { ...item, strip: item.strip && "off", tint: RED };
          // Per-mode views keep CyanControls' fixed 3-column row/col layout (its
          // gaps are intentional). ALL just flows.
          const style: React.CSSProperties | undefined =
            mode === "ALL"
              ? undefined
              : {
                  gridRow: gridRowOf(it.row ?? 0),
                  gridColumn:
                    it.colSpan && it.colSpan > 1
                      ? `${(it.col ?? 0) + 1} / span ${it.colSpan}`
                      : `${(it.col ?? 0) + 1}`,
                };

          const tvOn = it.topic === "tv" && it.command === "power" && info.tv?.state === "on";
          const active =
            (it.command === "SPEAKERS" && info.output === "speakers") ||
            (it.command === "HEADPHONES" && info.output === "headphones") ||
            lit === true ||
            tvOn;

          return (
            <button
              key={it.label}
              className={"ctl-btn" + (active ? " on" : "")}
              style={{ ...(style ?? {}), ["--tint" as string]: it.tint ?? "var(--text)" } as React.CSSProperties}
              onClick={() => (it.opens === "voices" ? setVoicesOpen(true) : run(it))}
            >
              <span className="ctl-ico" aria-hidden>
                {it.split
                  ? <span className="ctl-split" style={{ background: `linear-gradient(90deg, ${it.split[0]} 50%, ${it.split[1]} 50%)` }} />
                  : it.strip
                    ? <span className={"ctl-strip " + it.strip} />
                    : it.screens
                      ? <span className={"ctl-screens " + it.screens}><span className="ctl-mon" /><span className="ctl-mon" /></span>
                      : it.icon}
              </span>
              <span className="ctl-lbl">
                {name(it)}
                {active ? ` (${t(tvOn ? "controls_tv_on" : "controls_active")})` : ""}
              </span>
            </button>
          );
        })}
        {/* The PC's sound on this device: in the PC grid's empty cell. */}
        {mode === "PC" && (
          <div style={{ gridRow: gridRowOf(1), gridColumn: 2 }} className="ctl-audio-cell">
            <button
              className={"ctl-audio" + (pcAudio.on ? " on" : "")}
              aria-pressed={pcAudio.on}
              disabled={!pcAudio.on && managerUp !== true}
              onClick={togglePcAudio}
            >
              <span className="ctl-audio-dot"><Icon name="pcSound" size={22} className="" /></span>
              <span className="ctl-lbl">{t(pcAudio.on ? "controls_pc_audio_on" : "controls_pc_audio_off")}</span>
              <span className="ctl-audio-status muted">
                {managerUp === false
                  ? t("controls_manager_down")
                  : pcAudio.on
                    ? pcAudio.connected ? "" : t("connecting")
                    : pcAudio.error ? t(pcAudio.error) : ""}
              </span>
            </button>
          </div>
        )}
      </div>
      {voicesOpen && (
        <VoicesSheet
          voices={voices}
          onPick={playVoice}
          onClose={() => setVoicesOpen(false)}
        />
      )}
      {mode === "MOUSE" && <MousePad managerUp={managerUp} />}
      {mode === "REMOTES" && <Remotes info={info} onStatus={flash} />}
      </div>
    </div>
  );
}

// How a sensor field reads: its symbol and unit; anything else as "name value".
const SENSOR_FIELDS: Record<string, [string, string]> = {
  co2: ["CO₂", " ppm"],
  humidity: ["💧", " %"],
  temperature: ["🌡\uFE0F", " °C"], // FE0F: the colour emoji, not the text glyph (desktop browsers)
};

// CO₂ (ppm): over the first, time to air the room (yellow); over the second, air it now (red).
const CO2_LEVELS = [1000, 1400];
const co2Class = (v: unknown) =>
  typeof v !== "number" ? "" : v > CO2_LEVELS[1] ? " high" : v > CO2_LEVELS[0] ? " warn" : "";

/** One line per board and route under the volume card: CO₂ 640 ppm · 💧 48.2 % · 🌡 21.5 °C. */
function SensorsRow({ sensors }: { sensors: Sensors }) {
  const readings = Object.entries(sensors).flatMap(([device, routes]) =>
    Object.entries(routes).filter(([, r]) => r.at).map(([route, r]) => ({ key: `${device}/${route}`, r })));
  if (readings.length === 0) return null;
  return (
    <div className="ctl-sensors">
      {readings.map(({ key, r }) => {
        const fields = Object.entries(r).filter(([f]) => !["at", "stale"].includes(f));
        return (
        <div key={key} className={"ctl-sensor" + (r.stale ? " stale" : "")} title={key + (r.at ? ` · ${r.at}` : "")}
          style={{ gridTemplateColumns: `repeat(${fields.length}, 1fr)` }}>
          {fields.map(([f, v]) => {
              const [label, unit] = SENSOR_FIELDS[f] ?? [f, ""];
              return (
                <span key={f}>
                  {label} <b className={f === "co2" ? co2Class(v) : ""}>{v ?? "–"}</b>{v != null ? unit : ""}
                </span>
              );
            })}
        </div>
        );
      })}
    </div>
  );
}

/** GROW's Voices: a panel over the bottom of the screen, one button per voice CyanManager has;
 *  a tap plays it, and the panel stays open: its ✕, a tap above it or Back closes it. */
function VoicesSheet({ voices, onPick, onClose }: {
  voices: string[]; onPick: (name: string) => void; onClose: () => void;
}) {
  const { t } = useT();
  useBackToClose(onClose);
  return (
    <div className="modal-backdrop ctl-voices-backdrop" onClick={onClose}>
      <div className="fin-bottom-sheet ctl-voices-sheet" onClick={(e) => e.stopPropagation()}>
        <div className="fin-sheet-head">
          <h4>{t("controls_mode_voices")}</h4>
          <button className="ghost icon-only" title={t("close")} aria-label={t("close")} onClick={onClose}>
            <Icon name="close" size={16} className="" />
          </button>
        </div>
        <div className="ctl-voices">
          {voices.length === 0 && <p className="muted small">{t("controls_no_voices")}</p>}
          {voices.map((name) => (
            <button key={name} className="ctl-btn voice" onClick={() => onPick(name)}>
              <span className="ctl-lbl">{name}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
