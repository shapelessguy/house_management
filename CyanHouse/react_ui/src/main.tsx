import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { AlarmWindow, isAlarmWindow } from "./AlarmOverlay";
import { LoginGate } from "./LoginGate";
import { WeatherWindow, isWeatherWindow } from "./WeatherPopup";
import { ShareWindow, isShareWindow } from "./ShareTarget";
import { MonitorPage, isMonitorPage } from "./MonitorPage";
import "./styles.css";
import "./narrow";   // sets html.phone before the first render -- see narrow.ts

// /ui/?alarm is the Android shell's alarm window: only the alarm, on a
// see-through page. /ui/?weather is its weather window: only the overview.
if (isAlarmWindow) document.documentElement.classList.add("alarm-window");
if (isWeatherWindow) document.documentElement.classList.add("weather-window");
// / (the site's root, not /ui/) is the server monitor (MonitorPage).
// /ui/?share=<id> is its share window: only the folder picker, see-through.
if (isShareWindow) document.documentElement.classList.add("share-window");

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <LoginGate>
      {isMonitorPage ? <MonitorPage /> : isAlarmWindow ? <AlarmWindow /> : isWeatherWindow ? <WeatherWindow />
        : isShareWindow ? <ShareWindow /> : <App />}
    </LoginGate>
  </React.StrictMode>,
);
