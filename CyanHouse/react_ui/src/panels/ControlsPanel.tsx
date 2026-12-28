import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import createPlotlyComponent from "react-plotly.js/factory";
import Plotly from "plotly.js-dist-min";
import type { PlotParams } from "react-plotly.js";
import { api, ControlsInfo, follow, SensorHistory, Sensors } from "../api";
import { PcAudio, PcAudioState } from "../pcAudio";
import { Key, plotSeparators, useT } from "../i18n";
import { inShell, NativePcAudio, send, useNative } from "../native";
import { MousePad } from "./MousePad";
import { Remotes } from "./Remotes";
import { VoiceChat } from "./VoiceChat";
import { useBackToClose } from "../backClose";
import { usePhone } from "../narrow";
import { Icon, IconName, TINT } from "./icons";
import {
  ControlItem,
  ControlMode,
  MODE_CONFIGS,
  MODES,
  RED,
  VOLUME_ITEM,
  allItems,
} from "../controls";

const INFO_POLL_MS = 1000;
/** Holding the OS volume −/+ repeats its step: first after NUDGE_DELAY_MS,
 *  then every NUDGE_REPEAT_MS. */
const NUDGE_DELAY_MS = 1000;
const NUDGE_REPEAT_MS = 250;
const MODE_KEY = "cc.mode";
/** GROW, PC and the remotes (.ctl-fit) are drawn at one size, then zoomed to fill the
 *  space under the tabs: up to FIT_MAX on a big window, down to FIT_MIN on a small phone. */
const FIT_MIN = 0.85;
const FIT_MAX = 2.2;
/** A card of the desktop board may shrink its deck further: three of them share the screen. */
const CARD_FIT_MIN = 0.4;
/** Zooms the `.ctl-fit` that `sel` finds in `body` to fill it (between `min` and FIT_MAX). */
function useFit(body: React.RefObject<HTMLElement>, sel = ".ctl-fit", min = FIT_MIN) {
  useEffect(() => {
    const el = body.current;
    if (!el) return;
    let seen: Element | null = null;
    const fit = () => {
      const c = el.querySelector<HTMLElement>(sel);
      if (c && c !== seen) ro.observe((seen = c));
      if (!c) return;
      c.style.zoom = "1"; // its own size, unzoomed
      // Measured from the top: a centred one (a board card) would count its centring as taken.
      const jc = el.style.justifyContent;
      el.style.justifyContent = "flex-start";
      const r = c.getBoundingClientRect();
      const top = el.getBoundingClientRect().top;
      el.style.justifyContent = jc;
      if (!r.width || !r.height) return;
      // The height left for it: the body's, less what is above it (an empty grid, gaps,
      // paddings) and the paddings under it, which zoom leaves alone.
      const above = r.top - top + el.scrollTop;
      let below = 0;
      for (let p = c.parentElement; p && p !== el.parentElement; p = p.parentElement)
        below += parseFloat(getComputedStyle(p).paddingBottom) || 0;
      const cs = getComputedStyle(el);
      const w = el.clientWidth - (parseFloat(cs.paddingLeft) || 0) - (parseFloat(cs.paddingRight) || 0);
      const z = Math.min((w - 8) / r.width, (el.clientHeight - above - below - 4) / r.height);
      c.style.zoom = String(Math.min(FIT_MAX, Math.max(min, z)));
    };
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    // A new mode or remote: a new element to fit.
    const mo = new MutationObserver(fit);
    mo.observe(el, { childList: true, subtree: true });
    fit();
    return () => {
      ro.disconnect();
      mo.disconnect();
    };
  }, [body, sel, min]);
}

/** One panel of the desktop board: a header (the mode's icon and name), its deck zoomed to fit. */
function BoardCard({ mode, area, children }: { mode: keyof typeof MODE_LINE; area: string; children: React.ReactNode }) {
  const { t } = useT();
  const ref = useRef<HTMLElement>(null);
  useFit(ref, ".ctl-fit", CARD_FIT_MIN);
  const [icon, tint] = MODE_LINE[mode];
  return (
    <section ref={ref} className={"ctl-card " + area}>
      <h3 className="ctl-card-head">
        <span className="ctl-mode-icon" style={{ color: tint }}><Icon name={icon} size={16} className="" /></span>
        {t(MODE_KEYS[mode])}
      </h3>
      {children}
    </section>
  );
}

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
  "TV DIM": "ctlbtn_tv_dim",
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

const PLAYER_KEY = "controls.player";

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
  const bodyRef = useRef<HTMLDivElement>(null);
  // The phone's one-mode-at-a-time body; the board's cards fit their own.
  useFit(bodyRef, ".ctl-fit:not(.ctl-card .ctl-fit)");
  // Not a phone (a desktop, a tablet): REMOTES, GROW and PC on one board, no tabs;
  // the mouse opens full-screen over it.
  const board = !usePhone();
  const [mouseOpen, setMouseOpen] = useState(false);
  useBackToClose(() => setMouseOpen(false), board && mouseOpen);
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
  // The sensor row whose 24 h chart is open ("device/route"), if any.
  const [sensorChart, setSensorChart] = useState<string | null>(null);
  // The desk strips' last on/off as CyanHouse sent it (IR: no real feedback); null: not known.
  const [stripsOn, setStripsOn] = useState<boolean | null>(null);
  // The UV lights' last command, as CyanHouse remembers it (no feedback either); null: not known.
  const [uv, setUv] = useState<"on" | "off" | "auto" | null>(null);
  // The media player under PC's dial (an id of info.players): kept, across reloads too,
  // until it is gone; only then the first (playing before paused) takes its place.
  const [playerId, setPlayerIdState] = useState<string | null>(() => {
    try {
      return localStorage.getItem(PLAYER_KEY);
    } catch {
      return null;
    }
  });
  const setPlayerId = (id: string) => {
    setPlayerIdState(id);
    try {
      localStorage.setItem(PLAYER_KEY, id);
    } catch {
      /* ignore */
    }
  };
  const [playersOpen, setPlayersOpen] = useState(false);
  useEffect(() => {
    const stop = new AbortController();
    follow<Sensors>("/api/controls/sensors", setSensors, stop.signal, 25, () => {});
    follow<{ on: boolean | null; uv?: "on" | "off" | "auto" | null }>("/api/controls/strips", (s) => {
      setStripsOn(s.on);
      setUv(s.uv ?? null);
    }, stop.signal, 25, () => {});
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
  const [chatOpen, setChatOpen] = useState(false);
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

  // GROW's and PC's keys by label: the board shows both decks whatever the mode.
  const pick = (label: string) => [...MODE_CONFIGS.GROW, ...MODE_CONFIGS.PC].find((i) => i.label === label)!;
  // The players CyanManager lists (undefined: it can't), and the one PLAY/PREV/NEXT go to:
  // the one picked while it is there, else the first (playing before paused). With none
  // listed those keys are off; with no list they are the PC's media keys.
  const players = info.players;
  const mediaPlayer = players && (players.find((p) => p.id === playerId) ?? players[0]);
  // Hold on to the one shown (it was the first, maybe): a pause elsewhere must not move it.
  useEffect(() => {
    if (mediaPlayer && mediaPlayer.id !== playerId) setPlayerId(mediaPlayer.id);
  }, [mediaPlayer?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const noPlayer = players !== undefined && !mediaPlayer;
  const media = async (it: ControlItem) => {
    if (!mediaPlayer) return run(it);
    try {
      await api.controlFn(it.command, { player: mediaPlayer.id });
      flash(`✓ ${name(it)} · ${mediaPlayer.name}`);
    } catch {
      flash(t("controls_failed", { label: name(it) }));
    }
  };
  /** One control: `shape` says how it is drawn (key, arc, half, pill; none: ALL's tile);
   *  `bare` draws only its icon (its name in the tooltip). */
  const button = (item: ControlItem, shape = "", bare = false, disabled = false) => {
    // A toggle: lit (true), dark (false) or not known (null: its press turns it on).
    const lit = item.toggle === "strips" ? stripsOn
      : item.toggle === "mousepad" ? (info.mousepad == null ? null : info.mousepad === "on")
      : item.toggle === "tvdim" ? (info.tv?.picture == null ? null : info.tv.picture === "Filmmaker") : null;
    const it: ControlItem = !item.toggle ? item
      : lit ? { ...item, command: item.off ?? item.command }
      : { ...item, strip: item.strip && "off", tint: RED };
    const tvOn = it.topic === "tv" && it.command === "power" && info.tv?.state === "on";
    const active =
      (it.command === "SPEAKERS" && info.output === "speakers") ||
      (it.command === "HEADPHONES" && info.output === "headphones") ||
      lit === true ||
      tvOn ||
      (it.topic === "lights" && it.command === uv) ||
      (it.command === "PLAY_PAUSE" && mediaPlayer?.status === "Playing");
    // On or off shows by its ring or colour alone: no "(on)" after its name.
    const label = name(it);
    return (
      <button
        key={it.label}
        className={"ctl-btn" + (shape ? " " + shape : "") + (active ? " on" : "")}
        style={{ ["--tint" as string]: it.tint ?? "var(--text)" } as React.CSSProperties}
        title={bare ? label : undefined}
        aria-label={bare ? label : undefined}
        aria-pressed={active || undefined}
        disabled={disabled}
        onClick={() => (it.opens === "voices" ? setVoicesOpen(true)
          : ["PLAY_PAUSE", "PREV", "NEXT"].includes(it.command) ? media(it) : run(it))}
      >
        <span className="ctl-ico" aria-hidden>
          {it.split
            ? <span className="ctl-split" style={{ background: `linear-gradient(90deg, ${it.split[0]} 50%, ${it.split[1]} 50%)` }} />
            : it.strip
              ? <span className={"ctl-strip " + it.strip} />
              : it.screens
                ? <span className={"ctl-screens " + it.screens}><span className="ctl-mon" /><span className="ctl-mon" /></span>
                : it.glyph
                  ? <Icon name={it.glyph} size={28} className="" />
                : it.command === "PLAY_PAUSE" && mediaPlayer
                  // What a press does to the player: pause it while it plays, else play it.
                  ? <Icon name={mediaPlayer.status === "Playing" ? "pause" : "play"} size={26} className="" />
                  : it.icon}
        </span>
        {!bare && <span className="ctl-lbl">{label}</span>}
      </button>
    );
  };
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

  // GROW: the lights as round keys, the UV dial (ON / AUTO / OFF), Voices.
  const growDeck = (
    <div className="ctl-deck ctl-fit">
      <div className="ctl-keys">{button(pick("Strips"), "key")}{button(pick("Top lights"), "key")}{button(pick("Mousepad"), "key")}</div>
      <div className="ctl-dial v">{button(pick("UV ON"), "arc up")}{button(pick("UV AUTO"), "arc mid")}{button(pick("UV OFF"), "arc down")}</div>
      {button(pick("Voices"), "pill")}
    </div>
  );
  /* PC: TV, this device's sound, the audio's power as round keys; then the
     screens' rocker, the player's dial (prev / play / next), the output's rocker. */
  const pcDeck = (
    <div className="ctl-deck ctl-fit">
      <div className="ctl-keys">
        {button(pick("TV ON/OFF"), "key")}
        {button(pick("TV DIM"), "key", false, info.tv?.state !== "on")}
        <button
          className={"ctl-audio" + (pcAudio.on ? " on" : "")}
          aria-pressed={pcAudio.on}
          disabled={!pcAudio.on && managerUp !== true}
          onClick={togglePcAudio}
        >
          <span className="ctl-audio-dot"><Icon name="pcSound" size={22} className="" /></span>
          <span className="ctl-lbl">{t("controls_pc_audio_streaming")}</span>
          <span className="ctl-audio-status muted">
            {pcAudio.on
              ? pcAudio.connected ? "" : t("connecting")
              : pcAudio.error ? t(pcAudio.error) : ""}
          </span>
        </button>
        {button(pick("AUDIO PWR"), "key")}
      </div>
      <div className="ctl-row">
        <div className="ctl-rocker">
          {button(pick("Screens ON"), "half", true)}
          {button(pick("Screens OFF"), "half", true)}
        </div>
        {/* A D-pad: the PC's volume up and down, the previous and next track, play in the middle. */}
        <div className="ctl-dial x">
          <button className="ctl-btn arc up ctl-hold" aria-label={t("controls_volume_up")} title={t("controls_volume_up")}
                  {...hold("VOLUME_UP")}>+</button>
          {button(pick("Prev"), "arc left", true, noPlayer)}{button(pick("PLAY"), "arc mid", true, noPlayer)}{button(pick("Next"), "arc right", true, noPlayer)}
          <button className="ctl-btn arc down ctl-hold" aria-label={t("controls_volume_down")} title={t("controls_volume_down")}
                  {...hold("VOLUME_DOWN")}>−</button>
        </div>
        <div className="ctl-rocker">
          {button(pick("PHONES"), "half", true)}
          {button(pick("Speaker"), "half", true)}
        </div>
      </div>
      {/* Who the dial's keys reach; a tap lists the others to pick from (PlayersSheet). */}
      {players !== undefined && (
        <button className={"ctl-player" + (noPlayer ? " none" : "")} disabled={noPlayer}
                onClick={() => setPlayersOpen(true)}>
          <span>{mediaPlayer ? mediaPlayer.artist || mediaPlayer.title || mediaPlayer.name : t("controls_no_player")}</span>
        </button>
      )}
    </div>
  );

  return (
    <div className="panel controls">
      {/* The volume card and the tabs: on top, or the left column of a
          phone held sideways (styles.css). */}
      <div className="ctl-head">
      <div className="ctl-top">
        {volumeCard}
        <button className="ctl-voice-open" title={t("voice_open")} aria-label={t("voice_open")} onClick={() => setChatOpen(true)}>
          <Icon name="mic" size={24} className="" />
        </button>
      </div>
      {chatOpen && <VoiceChat onClose={() => setChatOpen(false)} />}
      <SensorsRow sensors={sensors} onOpen={setSensorChart} />
      {sensorChart && <SensorChart which={sensorChart} onClose={() => setSensorChart(null)} />}
      {!board && (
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
      )}
      {(board || mode !== "MOUSE") && <p className="muted small ctl-status">{status || " "}</p>}
      </div>

      {/* Below the volume card and the tabs, which stay put: what scrolls,
          or, for the mouse, what fills the rest of the screen. */}
      <div ref={bodyRef} className={"ctl-body" + (board ? " board" : mode === "MOUSE" ? " fill" : "")}>
      {board && (
        <div className="ctl-board">
          <BoardCard mode="GROW" area="grow">{growDeck}</BoardCard>
          <BoardCard mode="PC" area="pc">{pcDeck}</BoardCard>
          {/* The remotes' column ends with the mouse's button: the pad opens full-screen. */}
          <div className="ctl-rem-col">
            <BoardCard mode="REMOTES" area="rem"><Remotes info={info} onStatus={flash} steady /></BoardCard>
            <button className="ctl-mouse-open" onClick={() => setMouseOpen(true)}>
              <span className="ctl-mode-icon" style={{ color: MODE_LINE.MOUSE[1] }}>
                <Icon name={MODE_LINE.MOUSE[0]} size={20} className="" />
              </span>
              {t(MODE_KEYS.MOUSE)}
            </button>
          </div>
        </div>
      )}
      {board && mouseOpen && createPortal(
        <div className="ctl-mouse-full" role="dialog" aria-label={t(MODE_KEYS.MOUSE)}>
          <div className="ctl-mouse-top">
            <span className="ctl-mode-icon" style={{ color: MODE_LINE.MOUSE[1] }}>
              <Icon name={MODE_LINE.MOUSE[0]} size={18} className="" />
            </span>
            <span>{t(MODE_KEYS.MOUSE)}</span>
            <button className="ctl-mouse-close" aria-label={t("close")} onClick={() => setMouseOpen(false)}>✕</button>
          </div>
          <MousePad managerUp={managerUp} />
        </div>,
        document.body,
      )}
      {!board && mode === "ALL" && <div className="ctl-grid all">{allItems().map((it) => button(it))}</div>}
      {!board && mode === "GROW" && growDeck}
      {!board && mode === "PC" && pcDeck}
      {voicesOpen && (
        <VoicesSheet
          voices={voices}
          onPick={playVoice}
          onClose={() => setVoicesOpen(false)}
        />
      )}
      {playersOpen && players && (
        <PlayersSheet
          players={players}
          picked={mediaPlayer?.id}
          onPick={(id) => {
            setPlayerId(id);
            setPlayersOpen(false);
          }}
          onClose={() => setPlayersOpen(false)}
        />
      )}
      {!board && mode === "MOUSE" && <MousePad managerUp={managerUp} />}
      {!board && mode === "REMOTES" && <Remotes info={info} onStatus={flash} />}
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

/** One line per board and route under the volume card: CO₂ 640 ppm · 💧 48.2 % · 🌡 21.5 °C.
 *  A click opens its last 24 h. */
function SensorsRow({ sensors, onOpen }: { sensors: Sensors; onOpen: (key: string) => void }) {
  const readings = Object.entries(sensors).flatMap(([device, routes]) =>
    Object.entries(routes).filter(([, r]) => r.at).map(([route, r]) => ({ key: `${device}/${route}`, r })));
  if (readings.length === 0) return null;
  return (
    <div className="ctl-sensors">
      {readings.map(({ key, r }) => {
        const fields = Object.entries(r).filter(([f]) => !["at", "stale"].includes(f));
        return (
        <div key={key} className={"ctl-sensor" + (r.stale ? " stale" : "")} title={key + (r.at ? ` · ${r.at}` : "")}
          role="button" tabIndex={0} onClick={() => onOpen(key)}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpen(key); } }}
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

const Plot = createPlotlyComponent(Plotly);
const DAY_MS = 24 * 3600 * 1000;
const FIELD_COLOR: Record<string, string> = { co2: "#5fd38d", humidity: "#4da3ff", temperature: "#ff9a4d" };
// A gap longer than this between samples (the board was down) breaks the line.
const STEP_S = 10; // as SENSORS_HISTORY_EVERY in api/config.py
const GAP_S = 3 * STEP_S;
// Each field's y axis while there is nothing to fit it to (a field not listed scales to its values).
const FIELD_RANGE: Record<string, [number, number]> = { co2: [500, 3000], humidity: [0, 100], temperature: [10, 45] };
// CO₂'s top follows the day: 3000 while it stays under 2500, else its highest, rounded up to 500.
const CO2_STEP = 500;
// Humidity and temperature fit the day: its lowest rounded down, its highest rounded up, by these.
const FIT_STEP: Record<string, number> = { humidity: 10, temperature: 5 };
function fieldRange(f: string, values: (number | null)[]): [number, number] | undefined {
  const r = FIELD_RANGE[f];
  const seen = values.filter((v): v is number => v != null);
  if (!r || !seen.length) return r;
  const low = Math.min(...seen), high = Math.max(...seen);
  if (f === "co2") return high < 2500 ? r : [r[0], Math.max(r[1], Math.ceil(high / CO2_STEP) * CO2_STEP)];
  const step = FIT_STEP[f];
  if (!step) return r;
  let lo = Math.floor(low / step) * step, hi = Math.ceil(high / step) * step;
  if (hi <= lo) hi = lo + step; // all on one multiple: still a band to draw in
  if (f === "humidity") [lo, hi] = [Math.max(0, lo), Math.min(100, hi)];
  return [lo, hi];
}
// The y axes' titles: words, as the emoji turn sideways there.
const FIELD_TITLE: Record<string, Key> = { co2: "controls_sensor_co2", humidity: "controls_sensor_humidity", temperature: "controls_sensor_temperature" };
const GRID = "#333";

/** A sensor row's last 24 h, one sample every 10 s: one chart per field, sharing the time axis.
 *  Fetched again after each new sample while open. Its ✕, a tap outside or Back closes it. */
function SensorChart({ which, onClose }: { which: string; onClose: () => void }) {
  const { t } = useT();
  useBackToClose(onClose);
  const [device, route] = which.split("/");
  const [data, setData] = useState<SensorHistory[string][string] | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    const load = () => api.sensorHistory(device, route)
      .then((h) => { if (live) setData(h[device]?.[route] ?? null); })
      .catch(() => { if (live) setData((d) => d ?? null); });
    load();
    // Just after each sample is written.
    let timer: number;
    const next = () => { timer = window.setTimeout(() => { load(); next(); }, STEP_S * 1000 - (Date.now() % (STEP_S * 1000)) + 1500); };
    next();
    return () => { live = false; window.clearTimeout(timer); };
  }, [device, route]);

  const fields = data ? Object.keys(data).filter((f) => f !== "t") : [];
  // Null where the samples stop for a while, so Plotly leaves a gap there.
  const x: (Date | null)[] = [];
  const ys: Record<string, (number | null)[]> = Object.fromEntries(fields.map((f) => [f, []]));
  data?.t.forEach((s, i) => {
    if (i > 0 && s - data.t[i - 1] > GAP_S) {
      x.push(new Date((data.t[i - 1] + STEP_S) * 1000));
      fields.forEach((f) => ys[f].push(null));
    }
    x.push(new Date(s * 1000));
    fields.forEach((f) => ys[f].push(data[f][i]));
  });
  const now = Date.now();
  const traces: PlotParams["data"] = fields.map((f, i) => {
    const [label, unit] = SENSOR_FIELDS[f] ?? [f, ""];
    return {
      x, y: ys[f], type: "scatter", mode: "lines", name: label, connectgaps: false,
      line: { color: FIELD_COLOR[f] ?? "#ccc", width: 1.6 },
      xaxis: "x", yaxis: i === 0 ? "y" : `y${i + 1}`,
      hovertemplate: `%{y}${unit}<extra>${label}</extra>`,
    };
  });
  const layout: Partial<PlotParams["layout"]> = {
    autosize: true,
    margin: { l: 56, r: 16, t: 8, b: 36 },
    paper_bgcolor: "rgba(0,0,0,0)",
    plot_bgcolor: "rgba(0,0,0,0)",
    font: { color: "#bbb" },
    separators: plotSeparators(),
    showlegend: false,
    hovermode: "x unified",
    hoverlabel: { bgcolor: "#1c2029", bordercolor: "#2a2f3a", font: { color: "#e6e6e6" } },
    grid: { rows: Math.max(1, fields.length), columns: 1, pattern: "coupled", ygap: 0.12 },
    // No zoom or pan: every new sample redraws the chart, which would undo them.
    dragmode: false,
    xaxis: { type: "date", range: [new Date(now - DAY_MS), new Date(now)], gridcolor: GRID, tickformat: "%H:%M", fixedrange: true,
      showspikes: false }, // no dashed line down the charts on hover
    // A frame round each chart: its top and bottom are the range's ends, where no grid line is drawn.
    shapes: fields.map((_, i) => ({
      type: "rect", xref: "x domain", yref: `${i === 0 ? "y" : `y${i + 1}`} domain`,
      x0: 0, x1: 1, y0: 0, y1: 1, line: { color: GRID, width: 1 }, layer: "below",
    })) as PlotParams["layout"]["shapes"],
    ...Object.fromEntries(fields.map((f, i) => {
      const [label, unit] = SENSOR_FIELDS[f] ?? [f, ""];
      const range = fieldRange(f, ys[f]);
      return [i === 0 ? "yaxis" : `yaxis${i + 1}`,
        { title: { text: (FIELD_TITLE[f] ? t(FIELD_TITLE[f]) : label) + (unit ? ` (${unit.trim()})` : "") },
          gridcolor: GRID, zeroline: false, automargin: true, fixedrange: true,
          ...(range ? { range, autorange: false } : {}) }];
    })),
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal sensor-chart" onClick={(e) => e.stopPropagation()}>
        <div className="fin-sheet-head">
          <h4>{which} · {t("controls_sensors_24h")}</h4>
          <button className="ghost icon-only" title={t("close")} aria-label={t("close")} onClick={onClose}>
            <Icon name="close" size={16} className="" />
          </button>
        </div>
        <div className="sensor-chart-body">
          {data === undefined ? null : fields.length === 0 || data!.t.length === 0
            ? <p className="muted small">{t("controls_sensors_no_history")}</p>
            : <Plot data={traces} layout={layout as PlotParams["layout"]} config={{ displayModeBar: false }}
                    style={{ position: "absolute", inset: 0 }} useResizeHandler />}
        </div>
      </div>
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

/** PC's media players, over the bottom of the screen like the voices: the one tapped
 *  gets the dial's play/pause, next and previous. */
function PlayersSheet({ players, picked, onPick, onClose }: {
  players: NonNullable<ControlsInfo["players"]>; picked?: string;
  onPick: (id: string) => void; onClose: () => void;
}) {
  const { t } = useT();
  useBackToClose(onClose);
  return (
    <div className="modal-backdrop ctl-voices-backdrop" onClick={onClose}>
      <div className="fin-bottom-sheet ctl-voices-sheet" onClick={(e) => e.stopPropagation()}>
        <div className="fin-sheet-head">
          <h4>{t("controls_players")}</h4>
          <button className="ghost icon-only" title={t("close")} aria-label={t("close")} onClick={onClose}>
            <Icon name="close" size={16} className="" />
          </button>
        </div>
        <div className="ctl-voices">
          {players.map((p) => (
            <button key={p.id} className={"ctl-btn voice" + (p.id === picked ? " on" : "")} onClick={() => onPick(p.id)}>
              {p.artist && <span className="ctl-lbl">{p.artist}</span>}
              {p.title && <span className="ctl-player-title">{p.title}</span>}
              <span className="ctl-player-app">{p.name}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
