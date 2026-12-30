import { useEffect, useState } from "react";
import { api, AdminPage, AdminUser } from "./api";
import { useBackToClose } from "./backClose";
import { ConfirmDialog } from "./ConfirmDialog";
import { Avatar, AvatarEditor } from "./Avatar";
import { Key, useT } from "./i18n";
import { usePhone } from "./narrow";
import { Icon, IconName, TINT } from "./panels/icons";

/** The admin page, from Settings: every user, their token, whether they are
 *  an admin, and the matrix of their permissions (api/routers/admin.py).
 *  A change is saved at once, and counts from the user's next request. On a
 *  wide screen the whole matrix, users by permissions; on a phone the users,
 *  and each one's own page. */

const PERM_LABEL: Record<string, Key> = {
  controls: "panel_controls", weather_overview: "env_overview", weather_forecast: "env_forecast",
  historical_weather: "env_historical", stocks_charts: "env_stocks", tables: "personal_tab_tables",
  finance: "personal_tab_finance", api_balances: "personal_tab_balances", food: "panel_food",
  calendar: "home_tab_calendar", apartment: "home_tab_apartment", apartment_manager: "perm_apartment_manager",
  movies: "perm_movies", music: "perm_music", plex_libraries: "perm_plex_libraries", media_editor: "perm_media_editor",
  publish: "perm_publish", image_allocation: "perm_image_allocation", doc_allocation: "perm_doc_allocation",
  system_stats: "perm_system_stats", Lansi: "perm_Lansi", Bullet: "perm_Bullet",
};
/** Each permission's icon and its tint, beside its name in the matrix and a user's page. */
const PERM_ICON: Record<string, [IconName, keyof typeof TINT]> = {
  admin: ["shield", "orange"],
  controls: ["panelControls", "teal"], weather_overview: ["sunCloud", "amber"], weather_forecast: ["cloudRain", "sky"],
  historical_weather: ["thermometer", "coral"], stocks_charts: ["panelCharts", "green"], tables: ["table", "blue"],
  finance: ["euro", "green"], api_balances: ["coins", "amber"], food: ["panelFood", "green"],
  calendar: ["calendars", "blue"], apartment: ["sofa", "violet"], apartment_manager: ["settings", "orange"],
  movies: ["film", "coral"], music: ["music", "pink"], plex_libraries: ["tv", "amber"], media_editor: ["edit", "sky"],
  publish: ["share", "teal"], image_allocation: ["image", "pink"], doc_allocation: ["files", "amber"],
  system_stats: ["chart", "blue"], Lansi: ["lock", "violet"], Bullet: ["bullet", "amber"],
};
const permIcon = (name: string) => {
  const it = PERM_ICON[name];
  return it && <span className="adm-perm-icon" style={{ color: TINT[it[1]] }}><Icon name={it[0]} size={16} className="" /></span>;
};
const GROUP_LABEL: Record<string, Key> = {
  controls: "panel_controls", environment: "panel_environment", personal: "panel_personal", food: "panel_food",
  home: "panel_home", media: "panel_media", other: "admin_group_other",
};
const TAB_PERMS = new Set(["controls", "weather_overview", "weather_forecast", "historical_weather", "stocks_charts",
  "tables", "finance", "api_balances", "food", "calendar", "apartment"]);
const errText = (e: unknown) => String(e).replace(/^Error:\s*/, "");

type Draft = Record<string, { perms?: Record<string, boolean | number>; admin?: boolean }>;
/** The page's values as they are now, saved or not, and how to change them. */
interface Edits {
  perm: (u: AdminUser, perm: string) => boolean | number;
  admin: (u: AdminUser) => boolean;
  /** Not saved yet: a permission, or (null) admin. */
  changed: (u: AdminUser, perm: string | null) => boolean;
  setPerm: (u: AdminUser, perm: string, value: boolean | number) => void;
  setAdmin: (u: AdminUser, admin: boolean) => void;
}
/** Drops the users with nothing left changed. */
const prune = (d: Draft): Draft => Object.fromEntries(
  Object.entries(d).filter(([, e]) => Object.keys(e.perms ?? {}).length || e.admin !== undefined));

export function UsersAdmin({ onClose }: { onClose: () => void }) {
  const { t, tn } = useT();
  const phone = usePhone();
  const [page, setPage] = useState<AdminPage | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [newName, setNewName] = useState("");
  // What was changed and not saved yet, per user: permissions and admin.
  // Only what differs from what is saved is kept.
  const [draft, setDraft] = useState<Draft>({});
  const [askLeave, setAskLeave] = useState(false);
  useEffect(() => { api.adminUsers().then(setPage, (e) => setError(errText(e))); }, []);

  const run = async (p: () => Promise<AdminPage>) => {
    setBusy(true);
    setError("");
    try { setPage(await p()); return true; } catch (e) { setError(errText(e)); return false; } finally { setBusy(false); }
  };
  const label = (name: string) => PERM_LABEL[name] ? t(PERM_LABEL[name]) : name;
  const kindOf = (perm: string) => page?.groups.flatMap((g) => g.permissions).find((p) => p.name === perm)?.kind ?? "flag";
  const savedPerm = (u: AdminUser, perm: string) => kindOf(perm) === "flag" ? !!u.permissions[perm] : Number(u.permissions[perm] || 0);
  const edits: Edits = {
    perm: (u, perm) => draft[u.name]?.perms?.[perm] ?? savedPerm(u, perm),
    admin: (u) => draft[u.name]?.admin ?? u.admin,
    changed: (u, perm) => perm === null ? draft[u.name]?.admin !== undefined : draft[u.name]?.perms?.[perm] !== undefined,
    setPerm: (u, perm, value) => setDraft((d) => {
      const perms = { ...(d[u.name]?.perms ?? {}) };
      if (value === savedPerm(u, perm)) delete perms[perm]; else perms[perm] = value;
      return prune({ ...d, [u.name]: { ...d[u.name], perms } });
    }),
    setAdmin: (u, admin) => setDraft((d) => {
      const { admin: _, ...rest } = d[u.name] ?? {};
      return prune({ ...d, [u.name]: admin === u.admin ? rest : { ...rest, admin } });
    }),
  };
  const count = Object.values(draft).reduce((n, e) => n + Object.keys(e.perms ?? {}).length + (e.admin !== undefined ? 1 : 0), 0);
  const save = async () => {
    const known = new Set(page?.users.map((u) => u.name));
    const mine = Object.entries(draft).filter(([name]) => known.has(name));
    if (await run(() => api.adminSave({
      permissions: mine.flatMap(([user, e]) => Object.entries(e.perms ?? {}).map(([name, value]) => ({ user, name, value }))),
      admins: mine.flatMap(([user, e]) => e.admin === undefined ? [] : [{ user, admin: e.admin }]),
    }))) setDraft({});
  };
  // Leaving with changes not saved asks first.
  const close = () => { if (count) setAskLeave(true); else onClose(); };
  useBackToClose(close);
  const user = open ? page?.users.find((u) => u.name === open) : undefined;

  const addForm = (
    <form className="adm-add" onSubmit={async (e) => {
      e.preventDefault();
      const name = newName.trim();
      if (name && await run(() => api.adminAddUser(name))) { setNewName(""); setOpen(name); }
    }}>
      <input value={newName} placeholder={t("admin_name_hint")} aria-label={t("name")} disabled={busy}
             autoCapitalize="none" autoCorrect="off" spellCheck={false}
             onChange={(e) => setNewName(e.target.value.toLowerCase())} />
      <button type="submit" disabled={busy || !/^[a-z0-9_]{1,40}$/.test(newName.trim())}>
        <Icon name="plus" size={16} className="" /><span>{t("admin_add")}</span>
      </button>
    </form>
  );

  const body = !page ? <p className="muted">{error || "…"}</p>
    : user ? <UserView page={page} user={user} busy={busy} label={label} edits={edits} run={run}
                       onBack={() => setOpen(null)} />
    : <>
        {addForm}
        {phone ? (
          <div className="adm-list">
            {page.users.map((u) => {
              const tabs = Object.keys(u.permissions).filter((k) => TAB_PERMS.has(k)).length;
              return (
                <button key={u.name} type="button" className="ghost adm-list-row" onClick={() => setOpen(u.name)}>
                  <Avatar name={u.name} url={u.avatar} size={32} />
                  <span className="adm-list-name">
                    <b>{u.name}{u.name === page.me && <small className="muted"> · {t("admin_you")}</small>}</b>
                    <small className="muted">
                      {[u.admin && t("admin_admin"), tn("admin_tabs", tabs)].filter(Boolean).join(" · ")}
                    </small>
                  </span>
                  <Icon name="right" size={16} className="" />
                </button>
              );
            })}
          </div>
        ) : (
          <div className="adm-grid-wrap">
            <table className="adm-grid">
              <thead>
                <tr>
                  <th rowSpan={2} className="adm-user-col adm-corner">{t("admin_users")}</th>
                  <th rowSpan={2} className="adm-vert"><div className="adm-vert-in"><span>{t("admin_admin")}</span>{permIcon("admin")}</div></th>
                  {page.groups.map((g) => (
                    <th key={g.group} colSpan={g.permissions.length} className="adm-group">
                      {GROUP_LABEL[g.group] ? t(GROUP_LABEL[g.group]) : g.group}
                    </th>
                  ))}
                </tr>
                <tr>
                  {page.groups.flatMap((g) => g.permissions.map((p, i) => (
                    <th key={p.name} className={"adm-vert" + (i === 0 ? " adm-first" : "")}><div className="adm-vert-in"><span>{label(p.name)}</span>{permIcon(p.name)}</div></th>
                  )))}
                </tr>
              </thead>
              <tbody>
                {page.users.map((u) => (
                  <tr key={u.name}>
                    <th className="adm-user-col">
                      <button type="button" className="ghost adm-user-btn" title={t("admin_details")} onClick={() => setOpen(u.name)}>
                        <Avatar name={u.name} url={u.avatar} size={22} />{u.name}
                      </button>
                    </th>
                    <td className={edits.changed(u, null) ? "adm-changed" : ""}>
                      <input type="checkbox" checked={edits.admin(u)} disabled={busy || u.name === page.me} aria-label={t("admin_admin")}
                             onChange={(e) => edits.setAdmin(u, e.target.checked)} />
                    </td>
                    {page.groups.flatMap((g) => g.permissions.map((p, i) => (
                      <td key={p.name} className={[i === 0 && "adm-first", edits.changed(u, p.name) && "adm-changed"].filter(Boolean).join(" ")}>
                        {p.kind === "flag"
                          ? <input type="checkbox" checked={!!edits.perm(u, p.name)} disabled={busy}
                                   aria-label={`${u.name}: ${label(p.name)}`}
                                   onChange={(e) => edits.setPerm(u, p.name, e.target.checked)} />
                          : <GbInput value={Number(edits.perm(u, p.name))} disabled={busy}
                                     label={`${u.name}: ${label(p.name)}`} onSave={(v) => edits.setPerm(u, p.name, v)} />}
                      </td>
                    )))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </>;

  const title = user ? user.name : t("admin_users");
  const back = user ? () => setOpen(null) : close;
  const content = <>{body}{page && error && <p className="error small">{error}</p>}</>;
  // Save and Discard: always there (the page doesn't jump), usable once
  // something is changed.
  const saveBar = (
    <div className="adm-savebar">
      <span className="muted">{count > 0 && tn("admin_changes", count)}</span>
      <button type="button" className="ghost" disabled={busy || !count} onClick={() => setDraft({})}>{t("admin_discard")}</button>
      <button type="button" className="adm-save" disabled={busy || !count} onClick={save}>
        <Icon name="tick" size={16} className="" /><span>{t("save")}</span>
      </button>
    </div>
  );
  const leave = askLeave && (
    <ConfirmDialog danger message={tn("admin_leave_ask", count)} yesLabel={t("admin_discard")}
                   onNo={() => setAskLeave(false)} onYes={() => { setAskLeave(false); onClose(); }} />
  );
  if (phone) return (
    <div className="modal-backdrop settings-full">
      <div className="settings-full-page adm-page">
        <button className="ghost back-bar" onClick={back}>
          <Icon name="left" size={16} className="back-bar-arrow" />
          <span className="back-bar-name">{title}</span>
        </button>
        <div className="settings-full-body">{content}</div>
        {saveBar}
      </div>
      {leave}
    </div>
  );
  return (
    <div className="modal-backdrop" onClick={close}>
      <div className={"modal adm-dialog" + (user ? " adm-dialog-user" : "")} role="dialog" aria-label={title}
           onClick={(e) => e.stopPropagation()}>
        <div className="fin-sheet-head">
          {user
            ? <button className="ghost adm-back" onClick={back}><Icon name="left" size={16} className="" /><h4>{title}</h4></button>
            : <h4>{title}</h4>}
          <button className="ghost icon-only" title={t("close")} aria-label={t("close")} onClick={close}>
            <Icon name="close" size={16} className="" />
          </button>
        </div>
        <div className="adm-body">{content}</div>
        {saveBar}
      </div>
      {leave}
    </div>
  );
}

/** One user's own page: their token, admin, every permission, and removing them. */
function UserView({ page, user, busy, label, edits, run, onBack }: {
  page: AdminPage; user: AdminUser; busy: boolean; label: (name: string) => string; edits: Edits;
  run: (p: () => Promise<AdminPage>) => Promise<boolean>; onBack: () => void;
}) {
  const { t } = useT();
  useBackToClose(onBack);
  const [ask, setAsk] = useState<"token" | "remove" | null>(null);
  const [copied, setCopied] = useState(false);
  const self = user.name === page.me;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(user.token);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // No clipboard (plain http): the token is selectable on the page.
    }
  };
  return (
    <div className="adm-user">
      {/* Their picture: an admin may change anyone's. */}
      <AvatarEditor name={user.name} url={user.avatar} onChange={() => run(() => api.adminUsers())} />
      <div className="adm-token">
        <span className="adm-token-label">{t("admin_token")}</span>
        <code className="adm-token-text">{user.token}</code>
        <span className="adm-token-actions">
          <button type="button" className="ghost" onClick={copy}>{copied ? t("admin_copied") : t("admin_copy")}</button>
          <button type="button" className="ghost" disabled={busy} onClick={() => setAsk("token")}>
            <Icon name="restart" size={16} className="" /><span>{t("admin_new_token")}</span>
          </button>
        </span>
      </div>
      {user.has_password && <p className="muted small adm-note">{t("admin_has_password")}</p>}
      <label className={"settings-row" + (edits.changed(user, null) ? " adm-changed" : "")}>
        <span>{t("admin_admin")}</span>
        <input type="checkbox" checked={edits.admin(user)} disabled={busy || self}
               onChange={(e) => edits.setAdmin(user, e.target.checked)} />
      </label>
      {page.groups.map((g) => (
        <section key={g.group} className="adm-section">
          <h5 className="settings-group">{GROUP_LABEL[g.group] ? t(GROUP_LABEL[g.group]) : g.group}</h5>
          {g.permissions.map((p) => (
            <label key={p.name} className={"settings-row" + (edits.changed(user, p.name) ? " adm-changed" : "")}>
              <span className="adm-perm-name">{permIcon(p.name)}{label(p.name)}</span>
              {p.kind === "flag"
                ? <input type="checkbox" checked={!!edits.perm(user, p.name)} disabled={busy}
                         onChange={(e) => edits.setPerm(user, p.name, e.target.checked)} />
                : <GbInput value={Number(edits.perm(user, p.name))} disabled={busy} label={label(p.name)}
                           onSave={(v) => edits.setPerm(user, p.name, v)} />}
            </label>
          ))}
        </section>
      ))}
      {!self && (
        <button type="button" className="danger adm-remove" disabled={busy} onClick={() => setAsk("remove")}>
          <Icon name="trash" size={18} className="" />{t("admin_remove")}
        </button>
      )}
      {ask === "token" && (
        <ConfirmDialog message={t("admin_new_token_ask", { name: user.name })} yesLabel={t("admin_new_token")}
                       onNo={() => setAsk(null)}
                       onYes={() => { setAsk(null); run(() => api.adminNewToken(user.name)); }} />
      )}
      {ask === "remove" && (
        <ConfirmDialog danger message={t("admin_remove_ask", { name: user.name })} yesLabel={t("remove")}
                       onNo={() => setAsk(null)}
                       onYes={async () => { setAsk(null); if (await run(() => api.adminRemoveUser(user.name))) onBack(); }} />
      )}
    </div>
  );
}

/** A space in GB: saved when left or on Enter, if it changed. */
function GbInput({ value, disabled, label, onSave }: {
  value: number; disabled: boolean; label: string; onSave: (v: number) => void;
}) {
  const [text, setText] = useState(String(value));
  useEffect(() => setText(String(value)), [value]);
  const save = () => {
    const v = Number(text.replace(",", "."));
    if (text.trim() === "" || !Number.isFinite(v) || v < 0) { setText(String(value)); return; }
    if (v !== value) onSave(v);
  };
  return (
    <input className="adm-gb" type="text" inputMode="decimal" value={text} disabled={disabled} aria-label={label}
           onChange={(e) => setText(e.target.value)} onBlur={save}
           onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); (e.target as HTMLInputElement).blur(); } }} />
  );
}
