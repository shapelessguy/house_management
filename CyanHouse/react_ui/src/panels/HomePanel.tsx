import { useEffect, useState } from "react";
import { sees } from "../api";
import { forget, useNative } from "../native";
import { useT } from "../i18n";
import { usePhone } from "../narrow";
import { CalendarPanel } from "./CalendarPanel";
import { MenuTab, TabIcon, TabMenu } from "./TabMenu";
import { TINT } from "./icons";

type HomeTab = "calendar" | "apartment";
// Each tab's key is also its id in permissions.visibility (api/auth.py's TABS).
const TABS: HomeTab[] = ["calendar", "apartment"];
const TAB_KEY = "home.tab";

function loadTab(): HomeTab {
  try {
    const raw = localStorage.getItem(TAB_KEY);
    if (raw && (TABS as string[]).includes(raw)) return raw as HomeTab;
  } catch {
    /* private mode / disabled storage */
  }
  return "calendar";
}

function saveTab(t: HomeTab): void {
  try {
    localStorage.setItem(TAB_KEY, t);
  } catch {
    /* ignore */
  }
}

/** The Home panel: the calendar and the apartment, as tabs in Charts' style
 *  (.env-tabs: a row of tabs on a wide screen, TabMenu on a phone). */
export function HomePanel({ visible }: { visible: string[] | null }) {
  const { t } = useT();
  const narrow = usePhone();
  const [chosen, setChosen] = useState<HomeTab>(loadTab);
  // App only shows this panel when at least one of its tabs is allowed; one
  // remembered from when it was allowed falls back to the first there is.
  const allowed = TABS.filter((x) => sees(visible, x));
  const tab: HomeTab = allowed.includes(chosen) ? chosen : allowed[0];
  const change = (x: HomeTab) => { setChosen(x); saveTab(x); };
  // An Apartment notification tapped on the phone (App brought this panel up).
  const opening = useNative<{ to: string }>("open");
  useEffect(() => {
    if (opening?.to !== "apartment") return;
    if (allowed.includes("apartment")) change("apartment");
    forget("open");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opening]);

  const tabs: MenuTab<HomeTab>[] = ([
    { key: "calendar", icon: "month", tint: TINT.blue, label: t("home_tab_calendar") },
    { key: "apartment", icon: "sofa", tint: TINT.violet, label: t("home_tab_apartment") },
  ] as MenuTab<HomeTab>[]).filter((x) => allowed.includes(x.key));

  return (
    <div className="panel home panel--column">
      <div className="env-tabs">
        {narrow ? (
          <TabMenu tabs={tabs} value={tab} onChange={change} />
        ) : tabs.map((x) => (
          <button key={x.key} className={tab === x.key ? "active" : ""} onClick={() => change(x.key)}>
            <TabIcon name={x.icon} tint={x.tint} />
            {x.label}
          </button>
        ))}
      </div>
      {tab === "calendar" ? <CalendarPanel /> : <ApartmentView />}
    </div>
  );
}

/** The Apartment tab: only its place for now, the content comes next. */
function ApartmentView() {
  const { t } = useT();
  return (
    <div className="panel apartment">
      <p className="muted">{t("home_apartment_soon")}</p>
    </div>
  );
}
