import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ControlsPanel } from "./panels/ControlsPanel";
import { EnvironmentPanel } from "./panels/EnvironmentPanel";
import { PersonalPanel } from "./panels/PersonalPanel";
import { FoodPanel } from "./panels/FoodPanel";
import { HomePanel } from "./panels/HomePanel";
import { MoviesPanel } from "./panels/MoviesPanel";
import { VoiceChat } from "./panels/VoiceChat";
import { AlarmOverlay } from "./AlarmOverlay";
import { WeatherPopup } from "./WeatherPopup";
import { inShell, useNative } from "./native";
import { sees, useVisibility } from "./api";
import { currentUsername } from "./auth";
import { Avatar } from "./Avatar";
import { SettingsDialog } from "./SettingsDialog";
import { usePhone } from "./narrow";
import { Key, useT } from "./i18n";
import { readCookie, writeCookie } from "./cookies";
import { Icon, IconName } from "./panels/icons";

type PanelId = "controls" | "environment" | "personal" | "food" | "home" | "media";
type Visible = string[] | null;

// Line icons in the button's colour, not emoji: an emoji keeps its own
// palette, which got lost on the active button's red. `tint` colours the
// icon of a button that is not the active one (styles.css, .sw-icon).
// Panels with tabs get the visibility list (api/auth.py: a panel shows when
// any of its tabs may, the list names the tabs) to show only those.
const PANELS: { id: PanelId; icon: IconName; tint: string; label: Key; render: (visible: Visible) => JSX.Element }[] = [
  { id: "controls", icon: "panelControls", tint: "#7fd1c7", label: "panel_controls", render: () => <ControlsPanel /> },
  // Calendar and Apartment ("calendar" was the panel's id before, the calendar alone).
  { id: "home", icon: "panelHome", tint: "#c9a2ff", label: "panel_home", render: (v) => <HomePanel visible={v} /> },
  { id: "environment", icon: "panelCharts", tint: "#7fb4ff", label: "panel_environment", render: (v) => <EnvironmentPanel visible={v} /> },
  { id: "personal", icon: "panelPersonal", tint: "#f2c46d", label: "panel_personal", render: (v) => <PersonalPanel visible={v} /> },
  { id: "food", icon: "panelFood", tint: "#9fd67f", label: "panel_food", render: () => <FoodPanel /> },
  // "media" is also its permission name in secrets.json's visibility lists
  // and the backend's require_panel ("movies" before, still accepted there).
  { id: "media", icon: "panelMedia", tint: "#ff9fc4", label: "panel_media", render: () => <MoviesPanel /> },
];

const LAST_SECTION_COOKIE = "last_section";
/** What the cookie holds instead of a panel while the chat is open. */
const CHAT = "chat";
/** Two clicks on Controls within this open the chat. Counted here: not every phone sends a dblclick. */
const DOUBLE_MS = 400;

function loadLastPanel(): PanelId {
  const saved = readCookie(LAST_SECTION_COOKIE);
  // The Media panel's and the Home panel's old ids.
  const v = saved === "movies" ? "media" : saved === "calendar" ? "home" : saved;
  return PANELS.some((p) => p.id === v) ? (v as PanelId) : "controls";
}

export default function App() {
  const { visible: visiblePanelIds, loaded, avatar } = useVisibility();
  const [panel, setPanelState] = useState<PanelId>(loadLastPanel);
  // The chat with Claude, in the place of the Controls panel.
  const [chat, setChat] = useState(() => readCookie(LAST_SECTION_COOKIE) === CHAT);
  const controlsClick = useRef(0);
  const setPanel = (id: PanelId) => {
    setPanelState(id);
    setChat(false);
    writeCookie(LAST_SECTION_COOKIE, id);
  };
  // A phone notification tapped: the music one to the Media panel, an
  // Apartment one to Home; the panel itself opens the tab (Music, Apartment)
  // and then forgets the request.
  const opening = useNative<{ to: string }>("open");
  useEffect(() => {
    if (opening?.to === "music") setPanel("media");
    if (opening?.to === "apartment") setPanel("home");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opening]);
  const pick = (id: PanelId) => {
    const now = Date.now();
    const twice = id === "controls" && now - controlsClick.current < DOUBLE_MS;
    controlsClick.current = id === "controls" && !twice ? now : 0;
    if (twice) {
      setChat(true);
      writeCookie(LAST_SECTION_COOKIE, CHAT);
    } else setPanel(id);
  };
  const username = currentUsername();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const phone = usePhone();
  const { t } = useT();

  // Icons only once the full labels no longer fit in the bar. The bar
  // measures itself rather than trusting a breakpoint, because how much room
  // the labels need depends on how many panels this user can see. `needed`
  // is the width the labelled bar overflowed at, so it comes back only once
  // there is really room for it again.
  const navRef = useRef<HTMLElement | null>(null);
  const [compact, setCompact] = useState(false);
  const needed = useRef(0);

  // Purely a UI nicety -- the APIs behind a hidden panel already 403 a
  // restricted user server-side (api/auth.py's require_panel) regardless of
  // this filter. But `loaded` gates rendering any panel at all below, so no
  // panel component mounts (and so no panel fires its own API calls) before
  // we actually know what's allowed -- otherwise a restricted user's very
  // first paint could still fire a request that comes back 403 for no
  // visible reason, a moment before the tab for it disappears anyway.
  const visible = visiblePanelIds === null
    ? PANELS
    : PANELS.filter((p) => visiblePanelIds.includes(p.id));
  // Falls back to the first visible panel without needing to resync `panel`
  // state itself -- covers a restricted user whose default "controls" isn't
  // in their list.
  const active = visible.find((p) => p.id === panel) ?? visible[0];

  // These own their own scrolling: the environment charts, the media library
  // and the dishes are each taller than the viewport, and only that column --
  // not the page, tab bar included -- should get a scrollbar.
  const fixedHeight = active?.id === "environment" || active?.id === "media" || active?.id === "controls"
    || active?.id === "food";

  useLayoutEffect(() => {
    const nav = navRef.current;
    if (!nav) return;
    const check = () => {
      if (!nav.classList.contains("compact")) {
        if (nav.scrollWidth > nav.clientWidth) {
          needed.current = nav.scrollWidth;
          setCompact(true);
        }
      } else if (nav.clientWidth >= needed.current) {
        setCompact(false);
      }
    };
    check();
    const ro = new ResizeObserver(check);
    ro.observe(nav);
    return () => ro.disconnect();
  }, [loaded, visible.length, compact]);

  return (
    <div className={"app" + (fixedHeight ? " app--fixed" : "")}>
      <header className="topbar">
        <nav className={"switcher" + (compact ? " compact" : "")} ref={navRef}>
          {loaded && visible.map((p) => (
            <button
              key={p.id}
              className={active && p.id === active.id && !(chat && p.id === "controls") ? "active" : ""}
              // Its name, wherever only the icon shows (compact, or a sideways phone's column).
              title={p.id === "controls" ? `${t(p.label)} · ${t("voice_open")}` : t(p.label)}
              onClick={() => pick(p.id)}
            >
              <span className="sw-icon" style={{ color: p.tint }}><Icon name={p.icon} size="1.25em" className="" /></span>
              <span className="sw-label">{t(p.label)}</span>
            </button>
          ))}
          {username && (
            // The user's picture (their initials until they set one): Settings,
            // with the picture, the account and Sign out.
            <button className="ghost whoami whoami-btn" onClick={() => setSettingsOpen(true)}
                    title={`${username} · ${t("settings")}`} aria-label={t("settings")}>
              <Avatar name={username} url={avatar} size={phone ? 34 : 40} />
            </button>
          )}
        </nav>
      </header>
      {settingsOpen && <SettingsDialog onClose={() => setSettingsOpen(false)} />}
      <main className="content">
        {!loaded ? (
          <p className="muted">{t("loading")}</p>
        ) : active ? (
          chat && active.id === "controls" ? <VoiceChat onClose={() => setPanel("controls")} /> : active.render(visiblePanelIds)
        ) : (
          <p className="muted">{t("no_panels")}</p>
        )}
      </main>
      {/* Alarms are calendar events -- nothing to check if this user can't
          see the calendar panel at all, and fetching anyway would just be a
          request the backend 403s for no visible reason. In the Android
          shell they are its own: it rings and opens its alarm window
          (/ui/?alarm), so the app itself never comes up for one. */}
      <AlarmOverlay enabled={loaded && !inShell
                             && sees(visiblePanelIds, "calendar")} />
      <WeatherPopup enabled={loaded && sees(visiblePanelIds, "weather_overview")} />
    </div>
  );
}
