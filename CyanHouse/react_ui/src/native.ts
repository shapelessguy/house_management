/** The Android shell (android_wrapper), when the page runs inside it.
 *
 *  The shell gives the page one object, `CyanNative` (androidx.webkit's
 *  addWebMessageListener, for this site's origin only): the page posts
 *  JSON commands to it ({t: "music.play", ...}) and gets JSON state back
 *  ({type: "music", ...}) whenever something changes on the phone's side.
 *  The last state of each type is kept, so a panel opened later starts from
 *  it. In a browser there is no such object and nothing here does anything. */
import { useEffect, useState } from "react";

interface Channel {
  postMessage(message: string): void;
  onmessage: ((e: { data: string }) => void) | null;
}

const channel = (window as unknown as { CyanNative?: Channel }).CyanNative;

/** Whether the page runs inside the Android shell. */
export const inShell = !!channel;

const last = new Map<string, unknown>();
const listeners = new Map<string, Set<(state: unknown) => void>>();

if (channel) {
  channel.onmessage = (e) => {
    try {
      const m = JSON.parse(e.data) as { type: string };
      last.set(m.type, m);
      listeners.get(m.type)?.forEach((l) => l(m));
    } catch {
      /* not ours */
    }
  };
  // Tells the shell where to send state to; it answers with what it has.
  channel.postMessage(JSON.stringify({ t: "hello" }));
}

/** Done with the shell's latest `type` (a one-off request, like "open"):
 *  neither this page nor a reload of it acts on it again. */
export function forget(type: string) {
  last.delete(type);
  send(`${type}.done`);
}

export function send(t: string, body: object = {}) {
  channel?.postMessage(JSON.stringify({ ...body, t }));
}

/** The shell's latest state of `type`, kept up to date; undefined in a
 *  browser, or until the shell has said anything. */
export function useNative<T>(type: string): T | undefined {
  const [state, setState] = useState(() => last.get(type) as T | undefined);
  useEffect(() => {
    const l = (s: unknown) => setState(s as T);
    let set = listeners.get(type);
    if (!set) listeners.set(type, (set = new Set()));
    set.add(l);
    if (last.has(type)) setState(last.get(type) as T);
    return () => { set!.delete(l); };
  }, [type]);
  return state;
}

/** The phone's music player (the shell's MusicService). */
export interface NativeMusic {
  type: "music";
  key: string | null;   // the song's path, null with nothing loaded
  title: string;
  artist: string;
  playing: boolean;
  time: number;         // seconds
  length: number;
}

/** The phone's own settings (the shell's AlarmService): whether calendar
 *  alarms ring on it, whether the weather overview comes up at 07:00. */
export interface PhoneSettings {
  type: "settings";
  alarms: boolean;
  weather: boolean;
  /** Notifications from the Apartment tab (on unless turned off). Absent
   *  from an app built before it, which then shows no switch for it. */
  apartment?: boolean;
}

/** The phone's folder kept the same as the user's Documents (the shell's
 *  Sync.kt): its settings, and how the last sync went. */
export interface NativeSync {
  type: "sync";
  enabled: boolean;
  dir: string | null;  // none until picked
  mayWrite: boolean;   // "All files access" given
  running: boolean;
  ok: boolean | null;  // the last sync; null: never
  at: number;          // when it ended, ms; 0: never
  code: string;        // how it went: i18n sync_s_<code> (SettingsDialog)
  detail: string;      // what the code needs: a count, a path, rclone's words
  wifiOnly?: boolean;  // sync and share uploads only on Wi-Fi (older apps: absent)
  // While running, as rclone counts them: bytes and files sent either way,
  // of how many it knows of so far (absent from older apps, and 0 while it
  // is still comparing the two sides).
  bytes?: number;
  total?: number;
  files?: number;
  filesTotal?: number;
}

/** Files sent to CyanHouse from the phone's share sheet (the shell's
 *  Outbox.kt): the share waiting for its folder (ShareWindow asks),
 *  and the uploads under way. */
export interface NativeShare {
  type: "share";
  pending: { id: string; media: boolean; count: number; names: string[]; bytes: number; error: string | null }[];
  files: number;        // left to upload
  bytes: number;
  sending: boolean;
  waiting: "wifi" | "offline" | "signed_out" | "server" | null;
}

/** The phone's PC-audio player (the shell's PcAudioService). */
export interface NativePcAudio {
  type: "pcaudio";
  on: boolean;
  connected: boolean;
  error: string | null; // an i18n key, after it went off on its own
}
