import { useEffect, useState } from "react";
import { useBackToClose } from "./backClose";
import { LanguageSelect, useT } from "./i18n";
import { PasswordDialog, PasswordForm } from "./PasswordDialog";
import { currentUsername, logout } from "./auth";
import { AvatarEditor } from "./Avatar";
import { usePhone } from "./narrow";
import { Icon } from "./panels/icons";
import { api, sees } from "./api";
import { inShell, NativeShare, NativeSync, PhoneSettings, send, useNative } from "./native";
import { size } from "./ShareTarget";
import { UsersAdmin } from "./UsersAdmin";

/** The signed-in user's settings, behind their picture in the bar: the
 *  picture itself at the top (theirs to change), the app's language, their
 *  password (its own dialog, over this one) and Sign out. In
 *  the Android shell also the phone's own: whether calendar alarms ring on
 *  it, and whether the weather overview comes up at 07:00. On a phone it
 *  takes the whole screen, with the password form right in it and Sign
 *  out at the foot (the bar's name is the only way in there). */
export function SettingsDialog({ onClose }: { onClose: () => void }) {
  const { t } = useT();
  const [passwordOpen, setPasswordOpen] = useState(false);
  const phone = useNative<PhoneSettings>("settings");
  const sync = useNative<NativeSync>("sync");
  const share = useNative<NativeShare>("share");
  const narrow = usePhone();
  // The phone page's password section: a header row, the form under it once tapped.
  const [pwShown, setPwShown] = useState(false);
  // The admin page (an admin's only), over this one.
  const [isAdmin, setIsAdmin] = useState(false);
  const [adminOpen, setAdminOpen] = useState(false);
  // Their picture: the bar's follows by itself (the users' version moves).
  const username = currentUsername();
  const [avatar, setAvatar] = useState<string | null>(null);
  useEffect(() => {
    api.me().then((me) => { setIsAdmin(!!me.permissions?.admin); setAvatar(me.avatar ?? null); }, () => {});
  }, []);
  const avatarEditor = username && <AvatarEditor name={username} url={avatar} onChange={setAvatar} />;
  const signOutIcon = (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
         strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3v9" />
      <path d="M6.3 7.2a8 8 0 1 0 11.4 0" />
    </svg>
  );
  useBackToClose(onClose);
  // Images and Documents, whether this user has them at all (/api/me): the
  // folder sync is of Documents, the uploads go to either.
  const [has, setHas] = useState<{ images: boolean; documents: boolean; apartment: boolean } | null>(null);
  useEffect(() => {
    if (!inShell) return;
    api.me().then((me) => setHas({ images: !!me.permissions?.images, documents: !!me.permissions?.documents,
                                   apartment: sees(me.visible_panels, "apartment") }),
      () => setHas({ images: true, documents: true, apartment: false }));
  }, []);

  useEffect(() => {
    if (passwordOpen || adminOpen) return;  // Escape there closes only that one
    const key = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [passwordOpen, adminOpen, onClose]);

  // The phone's own settings in two groups: its notifications (calendar
  // alarms, the morning weather, the Apartment's), and the sync's and
  // uploads' together.
  const notifyRows = inShell && phone && (
    <>
      <label className="settings-row">
        <span>{t("phone_alarms")}</span>
        <input type="checkbox" checked={phone.alarms}
               onChange={(e) => send("settings", { alarms: e.target.checked })} />
      </label>
      <label className="settings-row">
        <span>{t("phone_weather")}</span>
        <input type="checkbox" checked={phone.weather}
               onChange={(e) => send("settings", { weather: e.target.checked })} />
      </label>
      {/* Only with the Apartment tab, and an app that knows the setting. */}
      {has?.apartment && phone.apartment !== undefined && (
        <label className="settings-row">
          <span>{t("phone_apartment")}</span>
          <input type="checkbox" checked={phone.apartment}
                 onChange={(e) => send("settings", { apartment: e.target.checked })} />
        </label>
      )}
    </>
  );
  const syncRows = inShell && has && (has.documents || has.images) && (sync || share) && (
    <>
      {sync && has.documents && <SyncRows sync={sync} />}
      {sync?.wifiOnly !== undefined && (
        <label className="settings-row">
          <span>{t("phone_wifi_only")}</span>
          <input type="checkbox" checked={sync.wifiOnly}
                 onChange={(e) => send("sync.set", { wifiOnly: e.target.checked })} />
        </label>
      )}
      {share && <ShareRows share={share} />}
    </>
  );

  if (narrow) return (
    <div className="modal-backdrop settings-full">
      <div className="settings-full-page">
        <button className="ghost back-bar" onClick={onClose}>
          <Icon name="left" size={16} className="back-bar-arrow" />
          <span className="back-bar-name">{t("settings")}</span>
        </button>
        <div className="settings-full-body">
          {avatarEditor}
          <h5 className="settings-group">{t("settings_general")}</h5>
          <label className="settings-row">
            <span>{t("language")}</span>
            <LanguageSelect />
          </label>
          {notifyRows && <>
            <h5 className="settings-group">{t("settings_notifications")}</h5>
            {notifyRows}
          </>}
          {syncRows && <>
            <h5 className="settings-group">{t("settings_sync")}</h5>
            {syncRows}
          </>}
          {isAdmin && <>
            <h5 className="settings-group">{t("admin_group")}</h5>
            <button type="button" className="ghost settings-full-section" onClick={() => setAdminOpen(true)}>
              <span>{t("admin_users")}</span>
              <Icon name="right" size={16} className="" />
            </button>
          </>}
          <h5 className="settings-group">{t("settings_account")}</h5>
          <button type="button" className="ghost settings-full-section" onClick={() => setPwShown(!pwShown)}>
            <span>{t("change_password")}</span>
            <Icon name="right" size={16} className={pwShown ? "open" : ""} />
          </button>
          {pwShown && <PasswordForm className="settings-full-password" />}
          <button type="button" className="danger settings-full-signout" onClick={logout}>
            {signOutIcon}
            {t("sign_out")}
          </button>
        </div>
      </div>
      {adminOpen && <UsersAdmin onClose={() => setAdminOpen(false)} />}
    </div>
  );

  return (
    <>
      <div className="modal-backdrop" onClick={onClose}>
        <div className="modal settings-dialog" onClick={(e) => e.stopPropagation()}>
          <h4>{t("settings")}</h4>
          {avatarEditor}
          <label className="settings-row">
            <span>{t("language")}</span>
            <LanguageSelect />
          </label>
          <div className="settings-row">
            <span>{t("password")}</span>
            <button type="button" onClick={() => setPasswordOpen(true)}>{t("change_password")}</button>
          </div>
          {isAdmin && (
            <div className="settings-row">
              <span>{t("admin_users")}</span>
              <button type="button" onClick={() => setAdminOpen(true)}>{t("admin_manage")}</button>
            </div>
          )}
          {notifyRows}
          {syncRows}
          <div className="row-actions">
            <button type="button" className="danger settings-signout" onClick={logout}>
              {signOutIcon}{t("sign_out")}
            </button>
            <button type="button" className="ghost" style={{ marginLeft: "auto" }} onClick={onClose}>{t("close")}</button>
          </div>
        </div>
      </div>
      {passwordOpen && <PasswordDialog onClose={() => setPasswordOpen(false)} />}
      {adminOpen && <UsersAdmin onClose={() => setAdminOpen(false)} />}
    </>
  );
}

/** The share sheet's uploads under way (the shell's Outbox.kt), and why
 *  they wait. */
function ShareRows({ share }: { share: NativeShare }) {
  const { t, tn } = useT();
  return (
    <>
      {share.files > 0 && (
        <div className="settings-row">
          <span>
            {tn("share_queue", share.files)}
            {share.waiting && <> · {t(`share_q_${share.waiting}` as Parameters<typeof t>[0])}</>}
          </span>
        </div>
      )}
    </>
  );
}

// The outcomes whose message says to tap Start over.
const START_OVER = new Set(["phone_missing", "phone_empty", "server_empty", "too_many_deletes"]);

// The codes Sync.kt reports a sync's outcome with ("done" is plural, apart).
const SYNC_CODES = new Set(["no_folder", "no_rclone", "need_access", "offline", "signed_out", "cannot_create",
  "keep_failed", "applied", "up_to_date", "too_long", "refused", "lost_track", "phone_empty", "server_empty", "phone_missing",
  "too_many_deletes", "failed", "wifi_only", "no_documents", "no_space"]);

/** The phone's folder sync (the shell's Sync.kt): which folder (none
 *  until picked, and it cannot be on without one), on or off, and the last sync. What goes to the phone is chosen per folder
 *  in Documents. */
function SyncRows({ sync }: { sync: NativeSync }) {
  const { t, tn, lang } = useT();
  // The last sync, in the user's language: when (the time; the date too if
  // not today) and how it went.
  const syncStatus = (s: NativeSync): string => {
    if (s.running) return t("phone_sync_running");
    if (s.code === "never" || !s.at) return t("sync_s_never");
    const at = new Date(s.at);
    const when = at.toDateString() === new Date().toDateString()
      ? at.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" })
      : at.toLocaleString(lang, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    const how = s.code === "done" ? tn("sync_s_done", Number(s.detail) || 0)
      : SYNC_CODES.has(s.code) ? t(`sync_s_${s.code}` as Parameters<typeof t>[0], { detail: s.detail })
      : s.code;  // from an older app: its own words
    return `${when} · ${how}`;
  };
  const syncButton = (
    <button type="button" className="ghost icon-btn" disabled={sync.running}
            title={t("phone_sync_now")} aria-label={t("phone_sync_now")}
            onClick={() => send("sync.now")}><Icon name="sync" size={18} className="" /></button>
  );
  return (
    <>
      <label className="settings-row">
        <span>{t("phone_sync")}</span>
        <input type="checkbox" checked={sync.enabled} disabled={!sync.dir}
               onChange={(e) => send("sync.set", { enabled: e.target.checked })} />
      </label>
      {/* The folder, picked with the phone's own folder picker; none at first. */}
      <div className="settings-row">
        <span className="settings-folder">
          {t("phone_sync_folder")}
          <small>{sync.dir ? sync.dir.replace(/^\/storage\/emulated\/0\//, "") : t("phone_sync_no_folder")}</small>
        </span>
        <button type="button" onClick={() => send("sync.pick")}>{t("phone_sync_choose")}</button>
      </div>
      {sync.enabled && <>
        {!sync.mayWrite && (
          <div className="settings-row">
            <span>{t("phone_sync_access_why")}</span>
            <button type="button" onClick={() => send("sync.access")}>{t("phone_sync_access")}</button>
          </div>
        )}
        {sync.running && sync.total ? (
          // How far: the bar by size (what decides how long it takes), level
          // with the button, the size and the files under both.
          <div className="settings-row sync-running">
            <span className="sync-bar" role="progressbar" aria-valuemin={0} aria-valuemax={100}
                  aria-valuenow={Math.round(100 * (sync.bytes ?? 0) / sync.total)}>
              <span style={{ width: `${Math.min(100, 100 * (sync.bytes ?? 0) / sync.total)}%` }} />
            </span>
            {syncButton}
            <small className="sync-detail">{t("phone_sync_progress", {
              size: `${size(sync.bytes ?? 0)} / ${size(sync.total)}`,
              files: `${sync.files ?? 0} / ${sync.filesTotal ?? 0}`,
            })}</small>
          </div>
        ) : (
          <div className="settings-row">
            <span className={sync.ok === false ? "error" : ""}>{syncStatus(sync)}</span>
            {syncButton}
          </div>
        )}
        {/* Start over (a merge of both sides that deletes nothing) only when
            the last sync stopped and says to use it. */}
        {!sync.running && START_OVER.has(sync.code) && (
          <div className="settings-row sync-startover">
            <button type="button" onClick={() => send("sync.now", { startOver: true })}>
              <Icon name="restart" size={16} className="" /> {t("phone_sync_startover")}
            </button>
          </div>
        )}
      </>}
    </>
  );
}
