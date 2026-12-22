import { CSSProperties, ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, Apartment, Apartments, AptBoard, AptClaim, AptExpense, AptExpenseBody, AptExpenseList, AptShopItem, AptShopList, AptStats, AptTask, useVersionPoll } from "../api";
import { useBackToClose } from "../backClose";
import { ConfirmDialog } from "../ConfirmDialog";
import { Key, num, useT } from "../i18n";
import { usePhone } from "../narrow";
import { CatTree, CategoryCards, CategorySelect, FinSheet, FormButtons, useCategoryTree } from "./CategoryTree";
import { Floating } from "./Floating";
import { Icon, IconName } from "./icons";
import { Avatar, hue, UserName } from "../Avatar";
import { CatIcon, IconPicker } from "./IconPicker";

const CHOSEN_KEY = "home.apartment";

/** Where an element's content sits across the screen (its left edge and
 *  width, padding left out), followed as it resizes: on a wide screen the
 *  fixed menu lines up with the list above it. Pass the
 *  returned setter as the element's ref. */
type Box = { x: number; w: number; ox: number };   // ox: its own left edge, padding and all
function useBox(): [(el: HTMLElement | null) => void, Box | null] {
  const [el, setEl] = useState<HTMLElement | null>(null);
  const [box, setBox] = useState<Box | null>(null);
  useLayoutEffect(() => {
    if (!el) return;
    const measure = () => {
      const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
      const pl = parseFloat(cs.paddingLeft) || 0, pr = parseFloat(cs.paddingRight) || 0;
      const x = Math.round(r.left + pl), w = Math.round(r.width - pl - pr), ox = Math.round(r.left);
      setBox((b) => (b && b.x === x && b.w === w && b.ox === ox ? b : { x, w, ox }));
    };
    measure();
    const seen = new ResizeObserver(measure);
    seen.observe(el);
    window.addEventListener("resize", measure);
    return () => { seen.disconnect(); window.removeEventListener("resize", measure); };
  }, [el]);
  return [setEl, box];
}
const boxStyle = (box: Box | null) =>
  (box ? { "--apt-x": `${box.x}px`, "--apt-w": `${box.w}px`, "--apt-ox": `${box.ox}px` } : undefined) as CSSProperties | undefined;
const NEW = "new";

function loadChosen(): number | null {
  try {
    const n = Number(localStorage.getItem(CHOSEN_KEY));
    return Number.isInteger(n) && n > 0 ? n : null;
  } catch {
    return null;
  }
}

function saveChosen(id: number): void {
  try {
    localStorage.setItem(CHOSEN_KEY, String(id));
  } catch {
    /* ignore */
  }
}

/** The apartments this user reaches (api/services/apartment.py), the one
 *  chosen, and whether they may make and change them. Everything of the
 *  Apartment tab belongs to the chosen one. */
export function useApartments(active: boolean) {
  const { apartment_groups: version } = useVersionPoll("apartment_groups");
  const [data, setData] = useState<Apartments | null>(null);
  const [error, setError] = useState("");
  const [chosen, setChosen] = useState<number | null>(loadChosen);

  useEffect(() => {
    if (!active) return;
    let alive = true;
    api.apartments()
      .then((d) => { if (alive) { setData(d); setError(""); } })
      .catch((e) => { if (alive) setError(String(e).replace(/^Error:\s*/, "")); });
    return () => { alive = false; };
  }, [active, version]);

  const choose = useCallback((id: number) => { setChosen(id); saveChosen(id); }, []);
  const list = data?.apartments ?? [];
  // One remembered that is gone (or never was this user's): the first there is.
  const current: Apartment | null = list.find((a) => a.id === chosen) ?? list[0] ?? null;
  return { data, error, current, choose, setData };
}

export type ApartmentsState = ReturnType<typeof useApartments>;

/** On the right of the tab row: the apartment shown. A manager picks it in
 *  a combobox that also holds "+ New apartment" (just a button while there
 *  is none), with a button to its settings. Anyone else: in one apartment,
 *  a button with its name; in several, the combobox and a button; either
 *  shows the apartment's tasks and people (ApartmentInfo). In none, an
 *  empty disabled combobox. */
export function ApartmentPicker({ state }: { state: ApartmentsState }) {
  const { t } = useT();
  const { data, current, choose, setData } = state;
  const [page, setPage] = useState<"new" | "settings" | "tasks" | "info" | null>(null);
  if (!data) return null;
  const manager = data.manager;
  const list = data.apartments;

  const changed = (d: Apartments & { created?: number }) => {
    setData(d);
    if (d.created) { choose(d.created); setPage("settings"); }
  };

  return (
    <div className="apt-picker">
      {!manager && list.length === 1 ? (
        <button className="apt-one" onClick={() => setPage("info")}>
          <Icon name="sofa" size={16} className="apt-icon" /><span>{list[0].name}</span>
        </button>
      ) : list.length === 0 ? (
        manager ? (
          <button onClick={() => setPage("new")}><Icon name="plus" size={14} className="apt-icon" /> {t("apt_new")}</button>
        ) : (
          <select disabled value=""><option value="">{t("apt_none")}</option></select>
        )
      ) : (
        <>
          <select
            value={current ? String(current.id) : ""}
            disabled={!manager && list.length < 2}
            aria-label={t("apt_choose")}
            onChange={(e) => {
              if (e.target.value === NEW) setPage("new");
              else choose(Number(e.target.value));
            }}>
            {list.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            {manager && <option value={NEW}>{"+ " + t("apt_new")}</option>}
          </select>
          {current && (
            <button className="ghost apt-edit" title={t(manager ? "apt_settings" : "apt_info")}
                    aria-label={t(manager ? "apt_settings" : "apt_info")}
                    onClick={() => setPage(manager ? "settings" : "info")}><Icon name="settings" size={16} className="apt-icon" /></button>
          )}
        </>
      )}
      {(page === "new" || (page === "settings" && current)) && (
        <ApartmentSettings apartment={page === "new" ? null : current} onClose={() => setPage(null)}
                           onChanged={changed} onTasks={() => setPage("tasks")} />
      )}
      {page === "info" && current && <ApartmentInfo apartment={current} onClose={() => setPage(null)} />}
      {page === "tasks" && current && <TasksSheet apartment={current} onClose={() => setPage("settings")} />}
    </div>
  );
}

/** An apartment's settings, as the app's own Settings: the whole screen with
 *  a back bar on a phone, a dialog on a wide screen. Its name (✎ to rename),
 *  its people (any CyanHouse user can be invited; being in one gives them
 *  the Apartment tab), its tasks, and deleting it. Every change is saved at
 *  once. A new apartment (`apartment` null) starts with only its name. */
function ApartmentSettings({ apartment, onClose, onChanged, onTasks }: {
  apartment: Apartment | null;
  onClose: () => void;
  onChanged: (d: Apartments & { created?: number }) => void;
  onTasks: () => void;
}) {
  const { t, lang } = useT();
  const phone = usePhone();
  const [users, setUsers] = useState<string[]>([]);
  const [renaming, setRenaming] = useState(apartment === null);
  const [name, setName] = useState(apartment?.name ?? "");
  const [taskCount, setTaskCount] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [askDelete, setAskDelete] = useState(false);
  useBackToClose(onClose, !askDelete);

  useEffect(() => {
    api.apartmentCandidates().then(setUsers).catch(() => {});
  }, []);
  useEffect(() => {
    if (apartment) api.aptTasks(apartment.id).then((x) => setTaskCount(x.length)).catch(() => {});
  }, [apartment]);
  useEffect(() => { if (apartment) setName(apartment.name); }, [apartment]);

  const run = async (what: () => Promise<Apartments & { created?: number }>) => {
    setBusy(true);
    setError("");
    try {
      onChanged(await what());
      return true;
    } catch (e) {
      setError(String(e).replace(/^Error:\s*/, ""));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const rename = async () => {
    const n = name.trim();
    if (!n) return;
    if (apartment && n === apartment.name) { setRenaming(false); return; }
    const ok = await run(() => apartment
      ? api.updateApartment(apartment.id, { name: n })
      : api.createApartment({ name: n, members: [] }));
    if (ok) setRenaming(false);
  };
  const cancelRename = () => {
    if (!apartment) onClose();
    else { setName(apartment.name); setRenaming(false); }
  };
  const members = apartment?.members ?? [];
  const setMembers = (m: string[]) => apartment && run(() => api.updateApartment(apartment.id, { members: m }));
  const invitable = users.filter((u) => !members.includes(u));

  const nameRow = renaming ? (
    <form className="apt-name-row" onSubmit={(e) => { e.preventDefault(); rename(); }}>
      <input value={name} maxLength={80} placeholder={t("apt_name_ph")} aria-label={t("apt_name")}
             onChange={(e) => setName(e.target.value)}
             onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); cancelRename(); } }} />
      <button type="button" className="ghost icon-btn" title={t("cancel")} aria-label={t("cancel")} onClick={cancelRename}>
        <Icon name="close" size={18} className="apt-icon" />
      </button>
      <button type="submit" className="ghost icon-btn apt-ok" title={t("save")} aria-label={t("save")}
              disabled={busy || !name.trim()}>
        <Icon name="tick" size={18} className="apt-icon" />
      </button>
    </form>
  ) : (
    <div className="apt-name-row">
      <h3 className="apt-name">{apartment?.name}</h3>
      <button className="ghost icon-btn" title={t("apt_rename")} aria-label={t("apt_rename")} onClick={() => setRenaming(true)}>
        <Icon name="edit" size={18} className="apt-icon" />
      </button>
    </div>
  );

  const body = (
    <div className="apt-settings-body">
      {nameRow}
      {error && <p className="error small">{error}</p>}
      {apartment && <>
        {/* The people take the room there is (Organisation and Delete stay
            at the bottom); only their list scrolls. */}
        <section className="apt-people">
        <h5 className="apt-group">{t("apt_people")}</h5>
        <div className="apt-people-list">
        {members.length === 0 && <p className="muted small apt-empty-row">{t("apt_no_members")}</p>}
        {members.map((u) => (
          <div key={u} className="settings-row apt-row">
            <UserName name={u} size={28} />
            <button className="ghost icon-btn" title={t("apt_remove", { name: u })} aria-label={t("apt_remove", { name: u })}
                    disabled={busy} onClick={() => setMembers(members.filter((m) => m !== u))}>
              <Icon name="close" size={16} className="apt-icon" />
            </button>
          </div>
        ))}
        </div>
        {invitable.length > 0 && (
          <label className="settings-row apt-row apt-invite">
            <span><Icon name="plus" size={16} className="apt-icon" />{t("apt_invite")}</span>
            <select value="" disabled={busy} aria-label={t("apt_invite")}
                    onChange={(e) => e.target.value && setMembers([...members, e.target.value])}>
              <option value="">{t("apt_invite_pick")}</option>
              {invitable.map((u) => <option key={u} value={u}>{u}</option>)}
            </select>
          </label>
        )}
        </section>
        <h5 className="apt-group">{t("apt_organise")}</h5>
        <button type="button" className="ghost apt-row apt-link" onClick={onTasks}>
          <Icon name="reorder" size={18} className="apt-icon" />
          <span className="apt-link-label">{t("apt_tasks")}</span>
          {taskCount !== null && <span className="muted">{taskCount}</span>}
          <Icon name="right" size={16} className="apt-icon apt-link-arrow" />
        </button>
        {/* From when the Stats count: a new start when the people change. */}
        <label className="settings-row apt-row apt-stats-from">
          <span className="apt-link-label">
            <Icon name="chart" size={18} className="apt-icon" />
            <span>{t("apt_stats_from")}</span>
          </span>
          <span className="apt-stats-from-field">
            <input type="date" value={apartment.stats_from ?? ""} disabled={busy}
                   onChange={(e) => run(() => api.updateApartment(apartment.id, { stats_from: e.target.value || null }))} />
            {apartment.stats_from && (
              <button type="button" className="ghost icon-btn" title={t("apt_stats_from_clear")} aria-label={t("apt_stats_from_clear")}
                      disabled={busy} onClick={() => run(() => api.updateApartment(apartment.id, { stats_from: null }))}>
                <Icon name="close" size={16} className="apt-icon" />
              </button>
            )}
          </span>
        </label>
        {/* The due days of all its tasks stand still, and no reminders come, until it is off again. */}
        <label className="settings-row apt-row apt-freeze">
          <span className="apt-link-label">
            <Icon name="snow" size={18} className="apt-icon" />
            <span>
              {t("apt_freeze")}
              {apartment.frozen_since && <small className="muted">{t("apt_frozen_since", { date: shortDay(apartment.frozen_since, lang) })}</small>}
            </span>
          </span>
          <input type="checkbox" checked={!!apartment.frozen_since} disabled={busy}
                 onChange={(e) => run(() => api.updateApartment(apartment.id, { frozen: e.target.checked }))} />
        </label>
        <button type="button" className="danger apt-delete-btn" disabled={busy} onClick={() => setAskDelete(true)}>
          <Icon name="trash" size={18} className="apt-icon" />{t("apt_delete")}
        </button>
      </>}
      {askDelete && apartment && (
        <ConfirmDialog danger message={t("apt_delete_ask", { name: apartment.name })} yesLabel={t("delete")}
                       onNo={() => setAskDelete(false)}
                       onYes={async () => { setAskDelete(false); if (await run(() => api.deleteApartment(apartment.id))) onClose(); }} />
      )}
    </div>
  );

  const title = apartment ? t("apt_settings") : t("apt_new");
  if (phone) return (
    <div className="modal-backdrop settings-full">
      <div className="settings-full-page apt-settings-page">
        <button className="ghost back-bar" onClick={onClose}>
          <Icon name="left" size={16} className="back-bar-arrow" />
          <span className="back-bar-name">{title}</span>
        </button>
        <div className="settings-full-body">{body}</div>
      </div>
    </div>
  );
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal apt-settings-dialog" role="dialog" aria-label={title} onClick={(e) => e.stopPropagation()}>
        <div className="fin-sheet-head">
          <h4>{title}</h4>
          <button className="ghost icon-only" title={t("close")} aria-label={t("close")} onClick={onClose}>
            <Icon name="close" size={16} className="" />
          </button>
        </div>
        {body}
      </div>
    </div>
  );
}

type Section = "tasks" | "history" | "stats" | "shopping" | "expenses";
const SECTIONS: { key: Section; icon: IconName; label: Key }[] = [
  { key: "tasks", icon: "check", label: "apt_nav_tasks" },
  { key: "history", icon: "clock", label: "apt_nav_history" },
  { key: "stats", icon: "chart", label: "apt_nav_stats" },
  { key: "shopping", icon: "cart", label: "apt_nav_shopping" },
  { key: "expenses", icon: "euro", label: "apt_nav_expenses" },
];
/** How many things are on the apartment's shopping list, still to buy: the
 *  badge on Shopping in the menu. Fetched again on any apartment change. */
function useToBuyCount(apartmentId: number | undefined): number {
  const { apartment_groups: version } = useVersionPoll("apartment_groups");
  const [n, setN] = useState(0);
  useEffect(() => {
    if (apartmentId == null) { setN(0); return; }
    let alive = true;
    api.aptShopping(apartmentId)
      .then((s) => { if (alive) setN(s.items.filter((x) => !x.bought_at).length); })
      .catch(() => {});
    return () => { alive = false; };
  }, [apartmentId, version]);
  return n;
}

/** The Apartment tab's body: the chosen apartment's sections, picked in its
 *  own menu: a bar fixed at the bottom of the screen (on a wide one, a
 *  narrower bar in the middle). */
export function ApartmentView({ state }: { state: ApartmentsState }) {
  const { t } = useT();
  const { data, error, current } = state;
  const [panelRef, panelBox] = useBox();
  // Always Tasks first: coming back to the tab (or the app) starts there.
  const [section, setSection] = useState<Section>("tasks");
  const toBuy = useToBuyCount(current?.id);
  const pick = (s: Section) => {
    setSection(s);
    window.scrollTo({ top: 0 });
  };
  if (error) return <div className="panel apartment"><p className="error">{error}</p></div>;
  if (!data) return <div className="panel apartment"><p className="muted">{t("loading")}</p></div>;
  if (!current) {
    return (
      <div className="panel apartment">
        <p className="muted">{data.manager ? t("apt_empty_manager") : t("apt_empty")}</p>
      </div>
    );
  }
  const nav = (
    <nav className={"apt-nav apt-nav-bottom" + (panelBox ? " apt-fit" : "")} aria-label={t("home_tab_apartment")}
         style={boxStyle(panelBox)}>
      {SECTIONS.map((x) => (
        <button key={x.key} className={"apt-nav-btn" + (section === x.key ? " active" : "")}
                aria-current={section === x.key ? "page" : undefined} onClick={() => pick(x.key)}>
          <span className="apt-nav-icon">
            <Icon name={x.icon} size={22} className="apt-icon" />
            {x.key === "shopping" && toBuy > 0 && <b className="apt-nav-badge">{toBuy > 99 ? "99+" : toBuy}</b>}
          </span>
          <span>{t(x.label)}</span>
        </button>
      ))}
    </nav>
  );
  return (
    <div className="panel apartment apt-with-bottom-nav" ref={panelRef}>
      {section === "tasks" && <Board apartment={current} />}
      {section === "history" && <History apartment={current} manager={data.manager} />}
      {section === "stats" && <Stats apartment={current} />}
      {section === "shopping" && <Shopping apartment={current} />}
      {section === "expenses" && <Expenses apartment={current} />}
      {nav}
    </div>
  );
}

const DAY = 86400000;
/** Days from today (or the day `from`) to a YYYY-MM-DD day (negative: past). */
const daysTo = (iso: string, from?: string) =>
  Math.round((new Date(iso + "T00:00:00").getTime() - new Date(from ? from + "T00:00:00" : new Date().toDateString()).getTime()) / DAY);
const shortDay = (iso: string, lang: string) =>
  new Date(iso + "T00:00:00").toLocaleDateString(lang, { day: "numeric", month: "short" });
const errText = (e: unknown) => String(e).replace(/^Error:\s*/, "");

/** The Tasks section: the tasks with a due day, the most imminent first --
 *  those due or late flashing -- each claimable from its card; and a big
 *  Claim button for any task (with or without a due day), picked from a
 *  searchable list. Only tasks without subtasks are claimed: a task with them
 *  is done through them. A claim just made can be taken back from the bar
 *  it brings up (or from History). */
function Board({ apartment }: { apartment: Apartment }) {
  const { t, tn, lang } = useT();
  const { apartment_groups: version } = useVersionPoll("apartment_groups");
  const [board, setBoard] = useState<AptBoard | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [justClaimed, setJustClaimed] = useState<AptClaim[] | null>(null);
  const [picking, setPicking] = useState(false);
  // The task whose details are open (by id: it follows the board as it comes again).
  const [openId, setOpenId] = useState<number | null>(null);
  const tree = useCategoryTree(board?.tasks ?? []);
  const [boardRef, boardBox] = useBox();

  useEffect(() => {
    let alive = true;
    api.aptBoard(apartment.id)
      .then((b) => { if (alive) { setBoard(b); setError(""); } })
      .catch((e) => { if (alive) setError(errText(e)); });
    return () => { alive = false; };
  }, [apartment.id, version]);
  useEffect(() => {
    if (!justClaimed) return;
    const timer = window.setTimeout(() => setJustClaimed(null), 6000);
    return () => window.clearTimeout(timer);
  }, [justClaimed]);

  const act = async (p: Promise<AptBoard>, after?: (b: AptBoard) => void) => {
    setBusy(true);
    setError("");
    try { const b = await p; setBoard(b); after?.(b); } catch (e) { setError(errText(e)); } finally { setBusy(false); }
  };

  if (!board) return error ? <p className="error">{error}</p> : <p className="muted">{t("loading")}</p>;
  const parents = new Set(board.tasks.map((x) => x.parent_id).filter((x) => x != null));
  const leaves = tree.ordered.filter((o) => !parents.has(o.cat.id));
  const dated = leaves.filter((o) => o.cat.next_due).sort((a, b) => a.cat.next_due!.localeCompare(b.cat.next_due!));
  const claim = (ids: number[]) => act(api.claimAptTasks(apartment.id, ids), (b) => setJustClaimed(b.claims.slice(0, ids.length)));
  // Taking back what was just claimed: each claim, newest first.
  const undoAll = async (cs: AptClaim[]) => {
    setBusy(true);
    setError("");
    try { let b: AptBoard | null = null; for (const c of cs) b = await api.undoAptClaim(apartment.id, c.id); if (b) setBoard(b); }
    catch (e) { setError(errText(e)); } finally { setBusy(false); }
  };

  // Frozen: the days left stand still, so they are counted from the day the
  // board came (the page may stay open for days), and always told as days: a
  // date would move on every day.
  const frozen = board.frozen_since;
  const left = (iso: string) => daysTo(iso, frozen ? board.today : undefined);
  const dueLabel = (iso: string) => {
    const n = left(iso);
    if (n === 0) return <span className="apt-due today">{t("apt_due_today")}</span>;
    if (n < 0) return <span className="apt-due late">{tn("apt_due_late", -n)}</span>;
    if (n === 1) return <span className="apt-due">{t("apt_due_tomorrow")}</span>;
    if (n < 7 || frozen) return <span className="apt-due">{tn("apt_due_in", n)}</span>;
    return <span className="apt-due">{shortDay(iso, lang)}</span>;
  };

  const row = (o: (typeof leaves)[number]) => {
    const path = o.label.includes(" › ") ? o.label.slice(0, o.label.lastIndexOf(" › ")) : "";
    const n = o.cat.next_due && !frozen ? left(o.cat.next_due) : 1;   // frozen: none pulses
    return (
      <div key={o.cat.id} className={"fin-cat-card apt-board-row openable" + (n < 0 ? " apt-flash late" : n === 0 ? " apt-flash today" : "")}
           onClick={(e) => { if (!(e.target as HTMLElement).closest("button, a, input")) setOpenId(o.cat.id); }}>
        <CatIcon icon={o.cat.icon} />
        <span className="fin-cat-name fin-cat-name-2">
          {o.cat.name}
          {(path || o.cat.description) && <small className="fin-cat-detail">{[path, o.cat.description].filter(Boolean).join(" · ")}</small>}
        </span>
        <span className="apt-task-badge">
          {o.cat.next_due && dueLabel(o.cat.next_due)}
          <Effort task={o.cat} />
        </span>
        <button className="apt-claim" disabled={busy} title={t("apt_claim")} aria-label={t("apt_claim")}
                onClick={() => claim([o.cat.id])}>
          <Icon name="tick" size={16} className="apt-icon" /><span>{t("apt_claim")}</span>
        </button>
      </div>
    );
  };

  // The shortcuts: this user's most claimed tasks, filled up (at first: all)
  // with others in an order of their own that stays put.
  // As many as fit across: one per SHORTCUT_W of the list's width, at least
  // four (a phone held upright), at most SHORTCUTS_MAX.
  const many = !boardBox ? SHORTCUTS
    : Math.max(SHORTCUTS, Math.min(SHORTCUTS_MAX, Math.floor((boardBox.w + 6) / (SHORTCUT_W + 6))));
  const isLeaf = new Set(leaves.map((o) => o.cat.id));
  const top = board.my_top.filter((id) => isLeaf.has(id)).slice(0, many);
  const rest = leaves.map((o) => o.cat.id).filter((id) => !top.includes(id))
    .sort((a, b) => scramble(`${board.me}:${a}`) - scramble(`${board.me}:${b}`));
  const shortcuts = [...top, ...rest].slice(0, many)
    .map((id) => leaves.find((o) => o.cat.id === id)!);

  return (
    <div className={"apt-board apt-fill" + (frozen ? " apt-iced" : "")} ref={boardRef}>
      {error && <p className="error small">{error}</p>}
      <button className="apt-big-claim" disabled={busy || leaves.length === 0} onClick={() => setPicking(true)}>
        <Icon name="tick" size={22} className="apt-icon" /><span>{t("apt_claim_task")}</span>
      </button>
      {frozen && (
        <p className="apt-frozen"><Icon name="snow" size={16} className="apt-icon" />{t("apt_frozen_since", { date: shortDay(frozen, lang) })}</p>
      )}
      {/* Only this scrolls: the button above and the shortcuts below stay put. */}
      <div className="apt-scroll">
        {leaves.length === 0 ? <p className="muted">{t("apt_tasks_none_member")}</p>
          : dated.length === 0 ? <p className="muted">{t("apt_nothing_scheduled")}</p>
          : dated.map(row)}
      </div>
      {openId != null && board.tasks.some((x) => x.id === openId) && (
        <TaskDetails task={board.tasks.find((x) => x.id === openId)!} onClose={() => setOpenId(null)} />
      )}
      {picking && (
        <ClaimPicker tasks={tree.ordered} leaves={new Set(leaves.map((o) => o.cat.id))} onClose={() => setPicking(false)}
                     onPick={(ids) => { setPicking(false); claim(ids); }} dueLabel={dueLabel} />
      )}
      {shortcuts.length > 0 && (
        <div className="apt-shortcuts" role="group" aria-label={t("apt_shortcuts")}
             style={{ "--apt-n": shortcuts.length } as CSSProperties}>
          <h3 className="apt-shortcuts-title" aria-hidden>{t("apt_shortcuts")}</h3>
          {shortcuts.map((o) => (
            <button key={o.cat.id} className="apt-shortcut" disabled={busy} title={t("apt_claim_this", { name: o.label })}
                    onClick={() => claim([o.cat.id])}>
              <CatIcon icon={o.cat.icon} />
              <span>{o.cat.name}</span>
            </button>
          ))}
        </div>
      )}
      {justClaimed && (
        <div className="apt-snack" role="status">
          <span>{justClaimed.length === 1 ? t("apt_claimed", { name: justClaimed[0].task_name }) : t("apt_claimed_n", { n: justClaimed.length })}</span>
          <button className="ghost" disabled={busy}
                  onClick={() => { const cs = justClaimed; setJustClaimed(null); undoAll(cs); }}>
            {t("apt_unclaim")}
          </button>
        </div>
      )}
    </div>
  );
}

/** Claiming tasks: every task as its tree (a task's subtasks under it), the
 *  search keeping those whose path or description matches with the tasks
 *  above them. Tasks without subtasks are ticked, as many as were done; a
 *  task with subtasks ticks (or unticks) all of them. Then one Claim. */
function ClaimPicker({ tasks, leaves, onClose, onPick, dueLabel }: {
  tasks: { cat: AptTask; depth: number; label: string }[];
  leaves: Set<number>;
  onClose: () => void;
  onPick: (ids: number[]) => void;
  dueLabel: (iso: string) => ReactNode;
}) {
  const { t } = useT();
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const matches = (o: (typeof tasks)[number]) => {
    const text = (o.label + " " + o.cat.description).toLowerCase();
    return words.every((w) => text.includes(w));
  };
  // The list is depth-first: a task's descendants are the rows right after
  // it that sit deeper.
  const under = (i: number) => {
    const out: number[] = [];
    for (let k = i + 1; k < tasks.length && tasks[k].depth > tasks[i].depth; k++) out.push(k);
    return out;
  };
  const leavesUnder = (i: number) => under(i).map((k) => tasks[k].cat.id).filter((id) => leaves.has(id));
  // Shown: a matching subtask-less task, and every task above one.
  const shownLeaf = (k: number) => leaves.has(tasks[k].cat.id) && matches(tasks[k]);
  const visible = tasks.map((o, i) => leaves.has(o.cat.id) ? shownLeaf(i) : under(i).some(shownLeaf));
  const toggle = (ids: number[], on: boolean) => {
    const next = new Set(picked);
    for (const id of ids) if (on) next.add(id); else next.delete(id);
    setPicked(next);
  };
  // In the tree's order, so the claims come in it too.
  const chosen = tasks.map((o) => o.cat.id).filter((id) => picked.has(id));

  return (
    <FinSheet title={t("apt_claim_task")} onClose={onClose}>
      <div className="apt-picker-body">
        <label className="apt-search">
          <Icon name="search" size={18} className="apt-icon" />
          <input type="search" value={query} placeholder={t("apt_search_tasks")}
                 onChange={(e) => setQuery(e.target.value)} />
        </label>
        {!visible.some(Boolean) && <p className="muted">{t("apt_search_none")}</p>}
        {tasks.map((o, i) => {
          if (!visible[i]) return null;
          const leaf = leaves.has(o.cat.id);
          const ids = leaf ? [o.cat.id] : leavesUnder(i).filter((id) => visible[tasks.findIndex((x) => x.cat.id === id)]);
          const n = ids.filter((id) => picked.has(id)).length;
          const all = ids.length > 0 && n === ids.length;
          return (
            <label key={o.cat.id} className={"fin-cat-card apt-pick-row" + (leaf ? "" : " apt-pick-parent") + (all ? " on" : "")}
                   style={{ marginLeft: o.depth * 24 }}>
              <input type="checkbox" checked={all} ref={(el) => { if (el) el.indeterminate = n > 0 && !all; }}
                     onChange={() => toggle(ids, !all)} />
              <CatIcon icon={o.cat.icon} />
              <span className="fin-cat-name fin-cat-name-2">
                {o.cat.name}
                {leaf && o.cat.description && <small className="fin-cat-detail">{o.cat.description}</small>}
              </span>
              {leaf && (
                <span className="apt-task-badge">
                  {o.cat.next_due && dueLabel(o.cat.next_due)}
                  <Effort task={o.cat} />
                </span>
              )}
            </label>
          );
        })}
        <button className="apt-big-claim apt-pick-go" disabled={chosen.length === 0} onClick={() => onPick(chosen)}>
          <Icon name="tick" size={22} className="apt-icon" />
          <span>{chosen.length ? t("apt_claim_n", { n: chosen.length }) : t("apt_claim_pick")}</span>
        </button>
      </div>
    </FinSheet>
  );
}

const SHORTCUTS = 4;
const SHORTCUTS_MAX = 12;   // what the server sends of this user's most claimed
const SHORTCUT_W = 140;     // px a tile gets at least, on a wide screen
/** A number from a text, the same each time: an order that looks random but
 *  doesn't move about. */
function scramble(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return h >>> 0;
}

const HISTORY_PAGE = 50;

/** The History section: every claim, newest first, under its day; filtered
 *  by person and by task. A task's latest claim can be taken back by who
 *  made it (or a manager). */
function History({ apartment, manager }: { apartment: Apartment; manager: boolean }) {
  const { t, lang } = useT();
  const { apartment_groups: version } = useVersionPoll("apartment_groups");
  const [claims, setClaims] = useState<AptClaim[] | null>(null);
  const [more, setMore] = useState(false);
  // Pressed Show all: every claim, also when the list is fetched again.
  const [all, setAll] = useState(false);
  const [me, setMe] = useState("");
  const [who, setWho] = useState("");
  const [what, setWhat] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // The claim whose X was pressed: taken back once confirmed.
  const [askUndo, setAskUndo] = useState<AptClaim | null>(null);

  useEffect(() => {
    let alive = true;
    // One more than shown: whether there are more.
    (all ? api.aptAllClaims(apartment.id) : api.aptClaims(apartment.id, HISTORY_PAGE + 1))
      .then((c) => {
        if (!alive) return;
        setMore(!all && c.length > HISTORY_PAGE);
        setClaims(all ? c : c.slice(0, HISTORY_PAGE));
        setError("");
      })
      .catch((e) => { if (alive) setError(errText(e)); });
    api.aptBoard(apartment.id).then((b) => { if (alive) setMe(b.me); }).catch(() => {});
    return () => { alive = false; };
  }, [apartment.id, version, all]);
  const undo = async (c: AptClaim) => {
    setBusy(true);
    setError("");
    try {
      await api.undoAptClaim(apartment.id, c.id);
      setClaims((list) => list?.filter((x) => x.id !== c.id) ?? null);
    } catch (e) { setError(errText(e)); } finally { setBusy(false); }
  };
  // Anyone's thumbs down on a done task: pressed again, taken back.
  const down = async (c: AptClaim) => {
    setBusy(true);
    setError("");
    try {
      const n = await api.downAptClaim(apartment.id, c.id, !c.my_down);
      setClaims((list) => list?.map((x) => (x.id === n.id ? n : x)) ?? null);
    } catch (e) { setError(errText(e)); } finally { setBusy(false); }
  };

  if (!claims) return error ? <p className="error">{error}</p> : <p className="muted">{t("loading")}</p>;
  // A task's latest claim (the list is newest first): the one that can be taken back.
  const latest = new Set<number>();
  const seen = new Set<number>();
  for (const c of claims) if (c.task_id != null && !seen.has(c.task_id)) { seen.add(c.task_id); latest.add(c.id); }
  const people = [...new Set([...apartment.members, ...claims.map((c) => c.user)])].sort();
  const tasks = [...new Set(claims.map((c) => c.task_name))].sort((a, b) => a.localeCompare(b));
  const shown = claims.filter((c) => (!who || c.user === who) && (!what || c.task_name === what));
  const dayOf = (at: string) => {
    const n = -daysTo(at.slice(0, 10));
    return n === 0 ? t("apt_due_today") : n === 1 ? t("apt_yesterday")
      : new Date(at).toLocaleDateString(lang, { weekday: "long", day: "numeric", month: "long" });
  };

  const out: ReactNode[] = [];
  let day = "";
  for (const c of shown) {
    const d = c.claimed_at.slice(0, 10);
    if (d !== day) { day = d; out.push(<h5 key={"d" + d} className={"apt-group" + (out.length ? "" : " apt-group-first")}>{dayOf(c.claimed_at)}</h5>); }
    out.push(
      <div key={c.id} className="apt-claim-row">
        <CatIcon icon={c.task_icon} />
        <span className="apt-claim-what">
          <b>{c.task_name}</b>
          <small className="muted">{c.user} · {new Date(c.claimed_at).toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" })}</small>
        </span>
        {(c.effort > 0 || c.downs > 0) && <EffortValue value={c.effort} />}
        <button className={"ghost icon-btn apt-down" + (c.my_down ? " mine" : "")} disabled={busy}
                title={t(c.my_down ? "apt_down_undo" : "apt_down")} aria-label={t(c.my_down ? "apt_down_undo" : "apt_down")}
                aria-pressed={c.my_down} onClick={() => down(c)}>
          <Icon name="thumbDown" size={16} className="apt-icon" />{c.downs > 0 && <span>{c.downs}</span>}
        </button>
        {latest.has(c.id) && (c.user === me || manager) ? (
          <button className="ghost icon-btn" title={t("apt_unclaim")} aria-label={t("apt_unclaim")} disabled={busy}
                  onClick={() => setAskUndo(c)}>
            <Icon name="close" size={16} className="apt-icon" />
          </button>
        ) : <span className="apt-claim-gap" />}
      </div>,
    );
  }

  return (
    <div className="apt-board apt-fill">
      <div className="apt-filters">
        <select value={who} aria-label={t("apt_filter_who")} onChange={(e) => setWho(e.target.value)}>
          <option value="">{t("apt_filter_everyone")}</option>
          {people.map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
        <select value={what} aria-label={t("apt_filter_task")} onChange={(e) => setWhat(e.target.value)}>
          <option value="">{t("apt_filter_all_tasks")}</option>
          {tasks.map((x) => <option key={x} value={x}>{x}</option>)}
        </select>
      </div>
      {error && <p className="error small">{error}</p>}
      <div className="apt-scroll">
        {shown.length === 0 ? <p className="muted">{t("apt_history_none")}</p> : out}
        {more && <button className="ghost apt-more" onClick={() => setAll(true)}>{t("apt_load_more")}</button>}
      </div>
      {askUndo && (
        <ConfirmDialog danger yesLabel={t("apt_unclaim")}
                       message={t("apt_unclaim_ask", { name: askUndo.task_name, who: askUndo.user })}
                       onNo={() => setAskUndo(null)}
                       onYes={() => { const c = askUndo; setAskUndo(null); undo(c); }} />
      )}
    </div>
  );
}

type Period = "week" | "month" | "all";
const PERIODS: { key: Period; label: Key }[] = [
  { key: "week", label: "apt_this_week" }, { key: "month", label: "apt_this_month" }, { key: "all", label: "apt_all_time" },
];

/** The Stats section: per person, the tasks claimed and their effort
 *  (stars), this week, this month or all time; a bar each, longest first. */
function Stats({ apartment }: { apartment: Apartment }) {
  const { t, lang } = useT();
  const { apartment_groups: version } = useVersionPoll("apartment_groups");
  const [stats, setStats] = useState<AptStats | null>(null);
  const [period, setPeriod] = useState<Period>("all");
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    api.aptStats(apartment.id)
      .then((s) => { if (alive) { setStats(s); setError(""); } })
      .catch((e) => { if (alive) setError(errText(e)); });
    return () => { alive = false; };
  }, [apartment.id, version]);
  if (!stats) return error ? <p className="error">{error}</p> : <p className="muted">{t("loading")}</p>;
  const rows = [...stats.people].sort((a, b) => b[period].effort - a[period].effort || b[period].claims - a[period].claims);
  const top = Math.max(1, ...rows.map((r) => r[period].effort));
  return (
    <div className="apt-board apt-fill">
      <div className="apt-periods" role="tablist">
        {PERIODS.map((p) => (
          <button key={p.key} role="tab" aria-selected={period === p.key} className={period === p.key ? "active" : ""}
                  onClick={() => setPeriod(p.key)}>
            {p.key === "all" && apartment.stats_from
              ? t("apt_since", { date: new Date(apartment.stats_from + "T00:00:00").toLocaleDateString(lang, {
                  day: "numeric", month: "short",
                  ...(apartment.stats_from.slice(0, 4) !== String(new Date().getFullYear()) ? { year: "2-digit" } : {}),
                }) })
              : t(p.label)}
          </button>
        ))}
      </div>
      <div className="apt-scroll">
        {rows.map((r) => (
          <div key={r.user} className="apt-stat-row">
            <UserName name={r.user} size={26} className="apt-stat-name" />
            <span className="apt-stat-bar"><span style={{ width: `${(r[period].effort / top) * 100}%` }} /></span>
            <span className="apt-stat-num" title={t("apt_stat_effort")}>{r[period].effort}<span className="apt-star-on">★</span></span>
            <span className="apt-stat-num muted" title={t("apt_stat_claims")}>{r[period].claims}<Icon name="check" size={12} className="apt-icon" /></span>
          </div>
        ))}
        <StatsChart stats={stats} period={period} />
      </div>
    </div>
  );
}

/** Day keys (YYYY-MM-DD, local) from `from` to `to`, both in. */
function dayRange(from: string, to: string): string[] {
  const out: string[] = [];
  const d = new Date(from + "T00:00:00");
  for (let i = 0; i < 4000; i++) {
    const k = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    if (k > to) break;
    out.push(k);
    d.setDate(d.getDate() + 1);
  }
  return out;
}

/** A round step for about four lines across the chart. */
function niceStep(top: number): number {
  for (const m of [1, 10, 100, 1000]) for (const s of [1, 2, 5]) if (top / (s * m) <= 4) return s * m;
  return 10000;
}

/** Spreads labels wanted at `want` (centres, any order) at least `step`
 *  apart within [lo, hi], each as near its wish as it can: those that would
 *  overlap are grouped and the group centred on their wishes. */
function spread(want: number[], step: number, lo: number, hi: number): number[] {
  const order = want.map((y, i) => ({ y, i })).sort((a, b) => a.y - b.y);
  type Group = { items: { y: number; i: number }[]; top: number };
  const place = (g: Group) => {
    const n = g.items.length, mean = g.items.reduce((s, x) => s + x.y, 0) / n;
    g.top = Math.min(Math.max(mean - ((n - 1) * step) / 2, lo), Math.max(lo, hi - (n - 1) * step));
  };
  const groups: Group[] = [];
  for (const it of order) {
    const g: Group = { items: [it], top: 0 };
    place(g);
    groups.push(g);
    while (groups.length > 1) {
      const a = groups[groups.length - 2], b = groups[groups.length - 1];
      if (a.top + a.items.length * step <= b.top + 0.01) break;
      groups.pop();
      a.items.push(...b.items);
      place(a);
    }
  }
  const out = new Array<number>(want.length);
  for (const g of groups) g.items.forEach((it, k) => { out[it.i] = g.top + k * step; });
  return out;
}

/** The Stats chart: each person's stars added up day by day over the
 *  chosen period, a line each, their picture where it ends (today); pictures
 *  that would overlap move apart, a thin line back to where theirs ends. */
function StatsChart({ stats, period }: { stats: AptStats; period: Period }) {
  const { lang } = useT();
  const phone = usePhone();
  const [boxRef, box] = useBox();
  // As tall as the room left above the bottom menu (the screen's bottom without one).
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  const [room, setRoom] = useState(0);
  const ref = useCallback((e: HTMLDivElement | null) => { boxRef(e); setEl(e); }, [boxRef]);
  useLayoutEffect(() => {
    if (!el) return;
    const measure = () => {
      const nav = document.querySelector(".apt-nav-bottom");
      const bottom = nav ? nav.getBoundingClientRect().top : window.innerHeight;
      setRoom(Math.floor(bottom - el.getBoundingClientRect().top - 12));
    };
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [el, box, stats]);
  // Whatever still makes the page scroll (padding under a fixed menu, the
  // phone's bars) comes off the chart, down to its smallest.
  useLayoutEffect(() => {
    if (!el || room <= 0) return;
    let sp: HTMLElement | null = el.parentElement;
    while (sp && !/(auto|scroll)/.test(getComputedStyle(sp).overflowY)) sp = sp.parentElement;
    const scroller = sp ?? (document.scrollingElement as HTMLElement | null);
    if (!scroller) return;
    const over = scroller.scrollHeight - scroller.clientHeight;
    if (over > 0) setRoom((r) => Math.min(r, Math.floor(el.offsetHeight - over - 1)));
  }, [el, room]);
  const now = new Date();
  const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  const first = stats.people.flatMap((p) => Object.keys(p.days)).sort()[0];
  const from = stats.since[period] || (first && first < today ? first : today);
  const days = dayRange(from, today);
  const series = stats.people.map((p) => {
    let sum = 0;
    return { user: p.user, pts: [0, ...days.map((d) => (sum += p.days[d] ?? 0))] };
  });
  const top = Math.max(1, ...series.map((s) => s.pts[s.pts.length - 1]));
  const stepY = niceStep(top), yMax = Math.ceil(top / stepY) * stepY;

  const W = box?.w ?? 0, H = Math.max(160, room || (phone ? 220 : 260));
  const A = 24;                                   // a picture's size
  const L = 30, R = A + 16, T = A / 2 + 2, B = 22;
  const pw = Math.max(1, W - L - R), ph = H - T - B;
  const x = (i: number) => L + (i / Math.max(1, days.length)) * pw;
  const y = (v: number) => T + ph - (v / yMax) * ph;
  const ends = series.map((s) => y(s.pts[s.pts.length - 1]));
  const gap = Math.min(A + 2, (ph + A) / Math.max(1, series.length));
  const at = spread(ends, gap, T, T + ph);
  const ticks = Array.from({ length: Math.round(yMax / stepY) + 1 }, (_, k) => k * stepY);
  const dayLabel = (k: string) => new Date(k + "T00:00:00").toLocaleDateString(lang, { day: "numeric", month: "short" });
  const xLabels = days.length > 1
    ? [{ i: 0, k: days[0] }, ...(days.length >= 5 ? [{ i: Math.floor(days.length / 2), k: days[Math.floor(days.length / 2)] }] : []),
       { i: days.length, k: today }]
    : [{ i: days.length, k: today }];
  // The lowest drawn first: the leaders' lines on top.
  const drawn = series.map((s, i) => ({ ...s, i })).sort((a, b) => a.pts[a.pts.length - 1] - b.pts[b.pts.length - 1]);
  const ax = L + pw + 8 + A / 2;                  // the pictures' centre across

  return (
    <div className="apt-chart" ref={ref} style={{ height: H }}>
      {W > 0 && (
        <>
          <svg width={W} height={H} aria-hidden="true">
            {ticks.map((v) => (
              <g key={v}>
                <line x1={L} x2={L + pw} y1={y(v)} y2={y(v)} className="apt-chart-grid" />
                <text x={L - 6} y={y(v)} dy="0.32em" textAnchor="end" className="apt-chart-tick">{v}</text>
              </g>
            ))}
            {xLabels.map(({ i, k }, n) => (
              <text key={n} x={x(i)} y={H - 6} textAnchor={n === 0 && xLabels.length > 1 ? "start" : i === days.length ? "end" : "middle"}
                    className="apt-chart-tick">{dayLabel(k)}</text>
            ))}
            {drawn.map((s) => (
              <g key={s.user} style={{ color: `hsl(${hue(s.user)} 70% 62%)` }}>
                <polyline fill="none" stroke="currentColor" strokeWidth={2.25} strokeLinejoin="round" strokeLinecap="round"
                          points={s.pts.map((v, i) => `${x(i)},${y(v)}`).join(" ")} />
                <line x1={L + pw} y1={ends[s.i]} x2={ax - A / 2} y2={at[s.i]} stroke="currentColor" strokeWidth={1} opacity={0.6} />
                <circle cx={L + pw} cy={ends[s.i]} r={3} fill="currentColor" />
              </g>
            ))}
          </svg>
          {series.map((s, i) => (
            <span key={s.user} className="apt-chart-face" title={`${s.user}: ${num(s.pts[s.pts.length - 1], lang)}★`}
                  style={{ left: ax - A / 2, top: at[i] - A / 2, width: A, height: A,
                           boxShadow: `0 0 0 2px hsl(${hue(s.user)} 70% 62%)` }}>
              <Avatar name={s.user} size={A} />
            </span>
          ))}
        </>
      )}
    </div>
  );
}

/** The Shopping section: what to buy for the apartment. Anyone in it adds a
 *  thing; whoever bought some ticks them and presses Bought. Below, the
 *  purchase history (who bought what, when); unticking one there puts it back. */
function Shopping({ apartment }: { apartment: Apartment }) {
  const { t, lang } = useT();
  const { apartment_groups: version } = useVersionPoll("apartment_groups");
  const [items, setItems] = useState<AptShopItem[] | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Ticked, not yet marked bought: kept here until Bought is pressed.
  const [picked, setPicked] = useState<Set<number>>(new Set());
  // The history beyond its latest 50: there are more / Show all was pressed.
  const [more, setMore] = useState(false);
  const [all, setAll] = useState(false);
  // Just marked bought: the Add expense form, with them in it (and who bought them).
  const [toExpense, setToExpense] = useState<{ ids: number[]; names: string[] } | null>(null);
  const [me, setMe] = useState("");
  const got = (s: AptShopList) => { setItems(s.items); setMore(s.more); setMe(s.me); setError(""); };
  useEffect(() => {
    let alive = true;
    api.aptShopping(apartment.id, all)
      .then((s) => { if (alive) got(s); })
      .catch((e) => { if (alive) setError(errText(e)); });
    return () => { alive = false; };
  }, [apartment.id, version, all]);
  const act = (p: Promise<AptShopList>) => {
    setBusy(true);
    // A change answers with the latest 50; with Show all on, fetch them all again.
    return p.then((s) => (all ? api.aptShopping(apartment.id, true) : s)).then(got)
      .catch((e) => setError(errText(e))).finally(() => setBusy(false));
  };
  const add = () => {
    const n = name.trim();
    if (!n || busy) return;
    act(api.addAptShopping(apartment.id, n)).then(() => setName(""));
  };
  const toggle = (it: AptShopItem) => {
    if (it.bought_at) {
      // Back to buy, at once.
      setItems((s) => s && s.map((x) => x.id === it.id ? { ...x, bought_at: null } : x));
      act(api.setAptBought(apartment.id, [it.id], false));
      return;
    }
    setPicked((p) => { const n = new Set(p); if (n.has(it.id)) n.delete(it.id); else n.add(it.id); return n; });
  };
  if (!items) return error ? <p className="error">{error}</p> : <p className="muted">{t("loading")}</p>;
  const toBuy = items.filter((x) => !x.bought_at);
  // Only those still to buy (one may have been bought or removed meanwhile).
  const chosen = toBuy.filter((x) => picked.has(x.id)).map((x) => x.id);
  // Bought opens the Add expense form with the ticked items; they are marked
  // bought only when it is saved (closed without saving: nothing changes).
  const markBought = () => {
    if (!chosen.length || busy) return;
    const ids = new Set(chosen);
    setToExpense({ ids: chosen, names: toBuy.filter((x) => ids.has(x.id)).map((x) => x.name) });
  };
  const expenseSaved = (body: AptExpenseBody) =>
    api.addAptExpense(apartment.id, { ...body, shopping_ids: toExpense?.ids ?? [] }).then(() => {
      setToExpense(null);
      setPicked(new Set());
      return api.aptShopping(apartment.id, all).then(got);
    });
  const bought = items.filter((x) => x.bought_at);
  const when = (iso: string) => new Date(iso).toLocaleDateString(lang, { day: "numeric", month: "short" });
  const row = (it: AptShopItem) => (
    <li key={it.id} className={"apt-shop-row" + (it.bought_at ? " bought" : picked.has(it.id) ? " picked" : "")}>
      <label className="apt-shop-check">
        <input type="checkbox" checked={!!it.bought_at || picked.has(it.id)} onChange={() => toggle(it)} />
        <span className="apt-shop-what">
          <b>{it.name}</b>
          <small className="muted">
            {it.bought_at
              ? t("apt_shop_by", { who: it.bought_by ?? "", when: when(it.bought_at) })
              : t("apt_shop_by", { who: it.added_by, when: when(it.added_at) })}
          </small>
        </span>
      </label>
      <button className="icon-btn" title={t("apt_shop_remove", { name: it.name })} aria-label={t("apt_shop_remove", { name: it.name })}
              disabled={busy} onClick={() => act(api.deleteAptShopping(apartment.id, it.id))}>
        <Icon name="close" size={18} className="apt-icon" />
      </button>
    </li>
  );
  return (
    <div className="apt-board apt-shop apt-fill">
      <form className="apt-shop-add" onSubmit={(e) => { e.preventDefault(); add(); }}>
        <input value={name} maxLength={120} placeholder={t("apt_shop_ph")} aria-label={t("apt_shop_ph")}
               onChange={(e) => setName(e.target.value)} />
        <button type="submit" className="apt-claim" disabled={!name.trim() || busy}>
          <Icon name="plus" size={18} className="apt-icon" /> <span>{t("apt_shop_add")}</span>
        </button>
      </form>
      {error && <p className="error">{error}</p>}
      <div className="apt-scroll">
        {toBuy.length === 0 && <p className="muted">{t("apt_shop_none")}</p>}
        <ul className="apt-shop-list">{toBuy.map(row)}</ul>
        {toBuy.length > 0 && (
          <button className="apt-shop-mark" disabled={!chosen.length || busy} onClick={markBought}>
            <Icon name="cart" size={18} className="apt-icon" /> <span>{t("apt_shop_mark", { n: chosen.length })}</span>
          </button>
        )}
        {bought.length > 0 && (
          <>
            <h4 className="apt-shop-head">{t("apt_shop_bought")}</h4>
            <ul className="apt-shop-list">{bought.map(row)}</ul>
            {more && <button className="ghost apt-more" onClick={() => setAll(true)}>{t("apt_load_more")}</button>}
          </>
        )}
      </div>
      {toExpense && (
        <ExpenseSheet apartment={apartment} me={me} expense={null} manager={false} initialItems={toExpense.names}
                      onClose={() => setToExpense(null)} onSave={expenseSaved} />
      )}
    </div>
  );
}

const euro = (cents: number, lang: string) =>
  num(cents / 100, lang, { style: "currency", currency: "EUR", currencyDisplay: "narrowSymbol" });
/** "1,20" or "1.20" -> 120; "" -> null; anything else -> NaN. */
const parseCents = (text: string): number | null => {
  const s = text.trim().replace(/\s|€/g, "").replace(",", ".");
  if (!s) return null;
  const n = Number(s);
  return /^\d*\.?\d{0,2}$/.test(s) && Number.isFinite(n) ? Math.round(n * 100) : NaN;
};
/** 120 -> "1,20" (in the language's decimal mark), for an input. */
const centsText = (cents: number, lang: string) => {
  const s = (cents / 100).toFixed(2);
  return lang === "en" ? s : s.replace(".", ",");
};

/** The Expenses section: what was bought for the apartment, who paid and how
 *  much, newest first under its day; filtered by person and by item, with the
 *  total of what is shown. Add expense opens the form; an expense opens it too
 *  (to change it, for who added it, who paid it or a manager). */
function Expenses({ apartment }: { apartment: Apartment }) {
  const { t, tn, lang } = useT();
  const { apartment_groups: version } = useVersionPoll("apartment_groups");
  const [list, setList] = useState<AptExpenseList | null>(null);
  const [all, setAll] = useState(false);
  const [who, setWho] = useState("");
  const [paidFilter, setPaidFilter] = useState<"" | "open" | "paid">("");
  // A span of days (YYYY-MM-DD, either end open): with one, every expense is fetched.
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const wantAll = all || !!from || !!to;
  const [error, setError] = useState("");
  const [open, setOpen] = useState<AptExpense | "new" | null>(null);
  const [askPay, setAskPay] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let alive = true;
    api.aptExpenses(apartment.id, wantAll)
      .then((l) => { if (alive) { setList(l); setError(""); } })
      .catch((e) => { if (alive) setError(errText(e)); });
    return () => { alive = false; };
  }, [apartment.id, version, wantAll]);
  // A change answers with the latest 50; showing all (or a span of days), fetch them all again.
  const saved = (p: Promise<AptExpenseList>) =>
    p.then((l) => (wantAll ? api.aptExpenses(apartment.id, true) : l)).then((l) => { setList(l); setOpen(null); });

  if (!list) return error ? <p className="error">{error}</p> : <p className="muted">{t("loading")}</p>;
  const people = [...new Set([...apartment.members, ...list.expenses.map((e) => e.user)])].sort();
  const shown = list.expenses.filter((e) => (!who || e.user === who)
    && (!paidFilter || (paidFilter === "paid") === !!e.paid_back_at)
    && (!from || e.day >= from) && (!to || e.day <= to));
  const sum = shown.reduce((s, e) => s + e.total_cents, 0);
  const owed = shown.filter((e) => !e.paid_back_at);
  const owedSum = owed.reduce((s, e) => s + e.total_cents, 0);
  const payBack = (ids: number[], paid: boolean) => {
    setBusy(true);
    return saved(api.setAptPaidBack(apartment.id, ids, paid)).catch((e) => setError(errText(e))).finally(() => setBusy(false));
  };
  const dayOf = (d: string) => {
    const n = -daysTo(d);
    return n === 0 ? t("apt_due_today") : n === 1 ? t("apt_yesterday")
      : new Date(d + "T00:00:00").toLocaleDateString(lang, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  };
  const out: ReactNode[] = [];
  let day = "";
  for (const e of shown) {
    if (e.day !== day) { day = e.day; out.push(<h5 key={"d" + day} className={"apt-group" + (out.length ? "" : " apt-group-first")}>{dayOf(day)}</h5>); }
    out.push(
      <button key={e.id} className={"apt-exp-row" + (e.paid_back_at ? " paid" : "")} onClick={() => setOpen(e)}>
        <span className="apt-exp-who" title={e.user}><Avatar name={e.user} size={32} /></span>
        <span className="apt-claim-what">
          <b>{e.items.map((i) => i.name).join(", ")}</b>
          <small className="muted">{e.user} · {tn("apt_exp_items", e.items.length)}</small>
        </span>
        <span className="apt-exp-total">{euro(e.total_cents, lang)}</span>
        {e.paid_back_at
          ? <span className="apt-exp-paid" title={t("apt_exp_paid_back", { who: e.paid_back_by ?? "", when: new Date(e.paid_back_at).toLocaleDateString(lang) })}>
              <Icon name="tick" size={18} className="apt-icon" />
            </span>
          : <span className="apt-exp-paid" />}
      </button>,
    );
  }
  return (
    <div className="apt-board apt-fill">
      <button className="apt-big-claim" onClick={() => setOpen("new")}>
        <Icon name="plus" size={22} className="apt-icon" /><span>{t("apt_exp_add")}</span>
      </button>
      <div className="apt-filters apt-exp-filters">
        <select value={who} aria-label={t("apt_filter_who")} onChange={(e) => setWho(e.target.value)}>
          <option value="">{t("apt_filter_everyone")}</option>
          {people.map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
        <select value={paidFilter} aria-label={t("apt_exp_status")} onChange={(e) => setPaidFilter(e.target.value as typeof paidFilter)}>
          <option value="">{t("apt_exp_status_all")}</option>
          <option value="open">{t("apt_exp_status_open")}</option>
          <option value="paid">{t("apt_exp_status_paid")}</option>
        </select>
      </div>
      <div className="apt-filters apt-exp-dates">
        <input type="date" value={from} max={to || undefined} title={t("apt_exp_from")} aria-label={t("apt_exp_from")}
               className={from ? "" : "empty"} onChange={(e) => setFrom(e.target.value)} />
        <span className="apt-exp-dash">–</span>
        <input type="date" value={to} min={from || undefined} title={t("apt_exp_to")} aria-label={t("apt_exp_to")}
               className={to ? "" : "empty"} onChange={(e) => setTo(e.target.value)} />
        {(from || to) && (
          <button className="ghost icon-btn" title={t("apt_exp_dates_clear")} aria-label={t("apt_exp_dates_clear")}
                  onClick={() => { setFrom(""); setTo(""); }}>
            <Icon name="close" size={16} className="apt-icon" />
          </button>
        )}
      </div>
      {error && <p className="error small">{error}</p>}
      {shown.length > 0 && (
        <div className="apt-exp-sum">
          <span>{t("apt_exp_shown_total", { total: euro(sum, lang) })}</span>
          {owed.length > 0 && <b>{t("apt_exp_open_total", { total: euro(owedSum, lang) })}</b>}
        </div>
      )}
      {list.manager && owed.length > 0 && (
        <button className="apt-exp-pay" disabled={busy} onClick={() => setAskPay(true)}>
          <Icon name="tick" size={18} className="apt-icon" />
          <span>{t("apt_exp_pay_all", { n: owed.length, total: euro(owedSum, lang) })}</span>
        </button>
      )}
      <div className="apt-scroll">
        {shown.length === 0 ? <p className="muted">{t("apt_exp_none")}</p> : out}
        {list.more && !wantAll && <button className="ghost apt-more" onClick={() => setAll(true)}>{t("apt_load_more")}</button>}
      </div>
      {askPay && (
        <ConfirmDialog yesLabel={t("apt_exp_mark_paid")}
                       message={t("apt_exp_pay_ask", { n: owed.length, total: euro(owedSum, lang) })}
                       onNo={() => setAskPay(false)}
                       onYes={() => { setAskPay(false); payBack(owed.map((e) => e.id), true); }} />
      )}
      {open && (
        <ExpenseSheet apartment={apartment} me={list.me} expense={open === "new" ? null : open}
                      manager={list.manager}
                      onPaid={open === "new" ? undefined : (paid) => saved(api.setAptPaidBack(apartment.id, [open.id], paid))}
                      onClose={() => setOpen(null)}
                      onSave={(body) => saved(open === "new" ? api.addAptExpense(apartment.id, body)
                        : api.updateAptExpense(apartment.id, open.id, body))}
                      onDelete={open === "new" ? undefined : () => saved(api.deleteAptExpense(apartment.id, open.id))} />
      )}
    </div>
  );
}

type ExpLine = { key: number; name: string; price: string };
let expLineKey = 0;
const blankLine = (name = ""): ExpLine => ({ key: ++expLineKey, name, price: "" });
/** Always one empty line at the end, to type the next item in. */
const withBlank = (lines: ExpLine[]) => {
  const last = lines[lines.length - 1];
  return !last || last.name.trim() || last.price.trim() ? [...lines, blankLine()] : lines;
};

/** An expense's form: day, who paid, and the items -- each with its price, or
 *  just named with one total. A new one may start with items in it (those
 *  just marked bought in Shopping). Read-only for who may not change it. */
function ExpenseSheet({ apartment, me, expense, manager, initialItems, onPaid, onClose, onSave, onDelete }: {
  apartment: Apartment; me: string; expense: AptExpense | null; manager: boolean; initialItems?: string[];
  onPaid?: (paid: boolean) => Promise<unknown>; onClose: () => void;
  onSave: (body: AptExpenseBody) => Promise<unknown>; onDelete?: () => Promise<unknown>;
}) {
  const { t, lang } = useT();
  const readOnly = !!expense && !expense.can_edit;
  const changed = expense?.updated_at ?? expense?.created_at;
  const updatedNote = changed
    ? t("apt_exp_updated", { when: new Date(changed).toLocaleDateString(lang, { day: "numeric", month: "short", year: "numeric" }) })
    : null;
  const [day, setDay] = useState(expense?.day ?? today());
  const [paidBy, setPaidBy] = useState(expense?.user ?? me);
  const [itemized, setItemized] = useState(expense?.itemized ?? true);
  const [lines, setLines] = useState<ExpLine[]>(() => {
    const ls = expense ? expense.items.map((i) => ({ ...blankLine(i.name), price: i.price_cents == null ? "" : centsText(i.price_cents, lang) }))
      : (initialItems ?? []).map((n) => blankLine(n));
    return readOnly ? ls : withBlank(ls);
  });
  const [total, setTotal] = useState(expense && !expense.itemized ? centsText(expense.total_cents, lang) : "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [askDelete, setAskDelete] = useState(false);

  const setLine = (key: number, patch: Partial<ExpLine>) =>
    setLines((ls) => withBlank(ls.map((l) => (l.key === key ? { ...l, ...patch } : l))));
  const removeLine = (key: number) => setLines((ls) => withBlank(ls.filter((l) => l.key !== key)));

  const filled = lines.filter((l) => l.name.trim() || l.price.trim());
  const prices = filled.map((l) => parseCents(l.price));
  const totalCents = parseCents(total);
  const namesOk = filled.length > 0 && filled.every((l) => l.name.trim());
  const pricesOk = prices.every((c) => c != null && !Number.isNaN(c));
  const totalOk = totalCents != null && !Number.isNaN(totalCents);
  const sum = itemized ? prices.reduce<number>((s, c) => s + (c != null && !Number.isNaN(c) ? c : 0), 0) : (totalOk ? totalCents! : 0);
  const ok = namesOk && (itemized ? pricesOk : totalOk);
  const people = [...new Set([...apartment.members, ...(expense ? [expense.user] : [])])].sort();

  const submit = async () => {
    if (!ok || busy) return;
    setBusy(true);
    setError("");
    try {
      await onSave({
        paid_by: paidBy, day,
        items: filled.map((l, k) => ({ name: l.name.trim(), price_cents: itemized ? prices[k] : null })),
        total_cents: itemized ? null : totalCents,
      });
    } catch (e) { setError(errText(e)); } finally { setBusy(false); }
  };

  return (
    <FinSheet title={expense ? t("apt_exp_edit") : t("apt_exp_add")} onClose={onClose}>
      <form className="fin-form apt-exp-form" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        <div className="apt-exp-head">
          <label>{t("apt_exp_day")}
            <input type="date" value={day} required disabled={readOnly} onChange={(e) => setDay(e.target.value)} />
          </label>
          <label>{t("apt_exp_paid_by")}
            <select value={paidBy} disabled={readOnly} onChange={(e) => setPaidBy(e.target.value)}>
              {people.map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
          </label>
        </div>
        {!readOnly && (
          <div className="apt-periods" role="tablist">
            <button type="button" role="tab" aria-selected={itemized} className={itemized ? "active" : ""}
                    onClick={() => setItemized(true)}>{t("apt_exp_per_item")}</button>
            <button type="button" role="tab" aria-selected={!itemized} className={!itemized ? "active" : ""}
                    onClick={() => { if (itemized && !total && sum) setTotal(centsText(sum, lang)); setItemized(false); }}>
              {t("apt_exp_one_total")}
            </button>
          </div>
        )}
        <div className="apt-exp-lines">
          {lines.map((l, k) => {
            const blank = k === lines.length - 1 && !l.name.trim() && !l.price.trim() && !readOnly;
            const bad = itemized && !blank && Number.isNaN(parseCents(l.price));
            return (
              <div key={l.key} className="apt-exp-line">
                <input className="apt-exp-name" value={l.name} maxLength={120} disabled={readOnly}
                       placeholder={t("apt_exp_item")} aria-label={t("apt_exp_item")}
                       onChange={(e) => setLine(l.key, { name: e.target.value })} />
                {itemized && (
                  <input className="fin-amount apt-exp-price" inputMode="decimal" value={l.price} disabled={readOnly}
                         placeholder="0,00" aria-label={t("apt_exp_price")} aria-invalid={bad}
                         onChange={(e) => setLine(l.key, { price: e.target.value })} />
                )}
                {!readOnly && (blank ? <span className="apt-claim-gap" /> : (
                  <button type="button" className="ghost icon-btn" title={t("apt_shop_remove", { name: l.name })}
                          aria-label={t("apt_shop_remove", { name: l.name })} onClick={() => removeLine(l.key)}>
                    <Icon name="close" size={16} className="apt-icon" />
                  </button>
                ))}
              </div>
            );
          })}
        </div>
        <div className="apt-exp-total-row">
          <span>{t("apt_exp_total")}</span>
          {itemized || readOnly ? <b>{euro(itemized ? sum : expense!.total_cents, lang)}</b> : (
            <input className="fin-amount apt-exp-price" inputMode="decimal" value={total} placeholder="0,00"
                   aria-label={t("apt_exp_total")} aria-invalid={!!total.trim() && !totalOk}
                   onChange={(e) => setTotal(e.target.value)} />
          )}
        </div>
        {itemized && namesOk && !pricesOk && !readOnly && <p className="muted small">{t("apt_exp_need_price")}</p>}
        {expense?.paid_back_at && (
          <p className="apt-exp-paid-note">
            <Icon name="tick" size={18} className="apt-icon" />
            {t("apt_exp_paid_back", { who: expense.paid_back_by ?? "", when: new Date(expense.paid_back_at).toLocaleDateString(lang) })}
          </p>
        )}
        {manager && onPaid && expense && (
          <button type="button" className={expense.paid_back_at ? "ghost" : "apt-exp-pay"} disabled={busy}
                  onClick={async () => {
                    setBusy(true);
                    setError("");
                    try { await onPaid(!expense.paid_back_at); } catch (e) { setError(errText(e)); } finally { setBusy(false); }
                  }}>
            {!expense.paid_back_at && <Icon name="tick" size={18} className="apt-icon" />}
            <span>{t(expense.paid_back_at ? "apt_exp_unmark_paid" : "apt_exp_mark_paid")}</span>
          </button>
        )}
        {error && <p className="error small">{error}</p>}
        {!readOnly && (
          <FormButtons onCancel={onClose} onDelete={onDelete ? () => setAskDelete(true) : undefined} saveDisabled={!ok || busy}
                       note={updatedNote} />
        )}
        {readOnly && updatedNote && <p className="fin-form-note">{updatedNote}</p>}
      </form>
      {askDelete && expense && onDelete && (
        <ConfirmDialog danger yesLabel={t("delete")} message={t("apt_exp_delete_ask", { total: euro(expense.total_cents, lang) })}
                       onNo={() => setAskDelete(false)}
                       onYes={() => { setAskDelete(false); onDelete().catch((e) => setError(errText(e))); }} />
      )}
    </FinSheet>
  );
}

/** What a member sees of their apartment's setup, without changing it: its
 *  tasks (as a tree, with their icons) and its people. */
function ApartmentInfo({ apartment, onClose }: { apartment: Apartment; onClose: () => void }) {
  const { t } = useT();
  const { apartment_groups: version } = useVersionPoll("apartment_groups");
  const [tasks, setTasks] = useState<AptTask[] | null>(null);
  const [error, setError] = useState("");
  // The task whose details are open (by id: it follows the list as it comes again).
  const [openId, setOpenId] = useState<number | null>(null);
  useEffect(() => {
    api.aptTasks(apartment.id).then(setTasks).catch((e) => setError(String(e).replace(/^Error:\s*/, "")));
  }, [apartment.id, version]);
  const open = tasks?.find((x) => x.id === openId) ?? null;
  return (
    <FinSheet title={apartment.name} onClose={onClose}>
      <div className="apt-settings-body">
        <h5 className="apt-group apt-group-first">{t("apt_tasks")}</h5>
        {error && <p className="error small">{error}</p>}
        {!tasks ? !error && <p className="muted small">{t("loading")}</p>
          : tasks.length === 0 ? <p className="muted small apt-empty-row">{t("apt_tasks_none_member")}</p>
          : <CategoryCards cats={tasks} onOpen={(x) => setOpenId(x.id)}
                           badge={(x) => <TaskBadge task={x} leaf={!tasks.some((y) => y.parent_id === x.id)}
                                                    onVote={(v) => api.voteAptEffort(apartment.id, x.id, v).then(setTasks)} />} />}
        <h5 className="apt-group">{t("apt_people")}</h5>
        {apartment.members.map((u) => <div key={u} className="apt-row apt-person-row">{u}</div>)}
      </div>
      {open && <TaskDetails task={open} onClose={() => setOpenId(null)} />}
    </FinSheet>
  );
}

/** One task, for whoever tapped it (in the list of the apartment's tasks,
 *  or on the Tasks page): how often it comes and what to do. */
function TaskDetails({ task, onClose }: { task: AptTask; onClose: () => void }) {
  const { t } = useT();
  return (
    <FinSheet title={task.name} onClose={onClose} bottom>
      <div className="apt-task-details">
        <div className="apt-task-details-head">
          <CatIcon icon={task.icon} />
          <span className="muted">{repeatText(t, task) || t("apt_repeat_none")}</span>
        </div>
        <h5 className="apt-group">{t("apt_description")}</h5>
        {task.description
          ? <p className="apt-task-details-text">{task.description}</p>
          : <p className="muted">{t("apt_no_description")}</p>}
      </div>
    </FinSheet>
  );
}

/** An apartment's tasks and their subtasks, each with an icon: Finance's
 *  category cards (CategoryTree.tsx), dragged to reorder and nest. */
function TasksSheet({ apartment, onClose }: { apartment: Apartment; onClose: () => void }) {
  const { t } = useT();
  const phone = usePhone();
  const { apartment_groups: version } = useVersionPoll("apartment_groups");
  const [tasks, setTasks] = useState<AptTask[] | null>(null);
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [error, setError] = useState("");
  const [askDelete, setAskDelete] = useState<AptTask | null>(null);
  const tree = useCategoryTree(tasks ?? []);

  useEffect(() => {
    api.aptTasks(apartment.id).then(setTasks).catch((e) => setError(String(e).replace(/^Error:\s*/, "")));
  }, [apartment.id, version]);

  const apply = async (p: Promise<AptTask[]>, done = true) => {
    setError("");
    try {
      setTasks(await p);
      if (done) setEditing(null);
    } catch (e) {
      setError(String(e).replace(/^Error:\s*/, ""));
    }
  };
  const save = (id: number | null, body: TaskBody) =>
    apply(id == null ? api.createAptTask(apartment.id, body) : api.updateAptTask(apartment.id, id, body));

  // Edit and delete: words on a wide screen, icons on a phone (as Finance's).
  const actions = (id: number) => {
    const task = tasks?.find((x) => x.id === id);
    const remove = () => task && setAskDelete(task);
    return phone ? <>
      <button className="ghost icon-only" title={t("edit")} aria-label={t("edit")}
              onClick={() => setEditing(id)}><Icon name="edit" size={18} className="" /></button>
      <button className="ghost icon-only" title={t("delete")} aria-label={t("delete")}
              onClick={remove}><Icon name="trash" size={18} className="" /></button>
    </> : <>
      <button className="ghost" onClick={() => setEditing(id)}>{t("edit")}</button>
      <button className="ghost" onClick={remove}>{t("delete")}</button>
    </>;
  };

  return (
    <FinSheet title={t("apt_tasks_title", { name: apartment.name })} onClose={onClose} action={
      <button className="ghost icon-only fin-add" title={t("fin_new")} aria-label={t("fin_new")}
              onClick={() => { setError(""); setEditing("new"); }}>+</button>
    }>
      {error && <p className="fin-error">{error}</p>}
      {!tasks ? <p className="muted">{error ? "" : t("loading")}</p> : <>
        {editing === "new" && <TaskForm tree={tree} onSave={(b) => save(null, b)} onCancel={() => setEditing(null)} />}
        {tasks.length === 0 && editing !== "new" && <p className="muted">{t("apt_tasks_none")}</p>}
        <CategoryCards
          badge={(x) => <TaskBadge task={x} leaf={!tasks.some((y) => y.parent_id === x.id)}
                                   onVote={(v) => apply(api.voteAptEffort(apartment.id, x.id, v), false)} />}
          detail={(x) => x.description}
          cats={tasks}
          actions={actions}
          form={(task) => editing === task.id &&
            <TaskForm task={task} tree={tree} onSave={(b) => save(task.id, b)} onCancel={() => setEditing(null)} />}
          onMove={(parent, ids) => apply(api.moveAptTasks(apartment.id, parent, ids), false)}
        />
      </>}
      {askDelete && (
        <ConfirmDialog danger yesLabel={t("delete")}
                       message={t(tasks?.some((x) => x.parent_id === askDelete.id) ? "apt_task_delete_all_ask" : "apt_task_delete_ask",
                                  { name: askDelete.name })}
                       onNo={() => setAskDelete(null)}
                       onYes={() => { const id = askDelete.id; setAskDelete(null); apply(api.deleteAptTask(apartment.id, id), false); }} />
      )}
    </FinSheet>
  );
}

type TaskBody = Omit<AptTask, "id" | "sort" | "next_due" | "effort" | "votes" | "my_vote">;
type Repeat = AptTask["repeat"];
const REPEATS: Repeat[] = ["", "days", "weeks", "months"];
const today = () => new Date().toLocaleDateString("en-CA");

/** "Every 2 weeks", "Monthly, day 15", or nothing for a task with no repetition. */
function repeatText(t: ReturnType<typeof useT>["t"], task: Pick<AptTask, "repeat" | "repeat_every" | "repeat_day">): string {
  if (!task.repeat) return "";
  const n = task.repeat_every;
  const every = n > 1 ? t(`cal_every_${task.repeat}`, { n })
    : t(({ days: "cal_daily", weeks: "cal_weekly", months: "cal_monthly" } as const)[task.repeat]);
  return task.repeat === "months" ? t("apt_on_day", { every, day: task.repeat_day ?? 1 }) : every;
}

/** On a task's card: how often it comes and (a task without subtasks, the
 *  ones claimed) its effort, which a tap lets this user estimate. */
export function TaskBadge({ task, leaf, onVote }: {
  task: AptTask; leaf: boolean; onVote?: (effort: number | null) => Promise<unknown>;
}) {
  const { t } = useT();
  const rep = repeatText(t, task);
  return (
    <span className="apt-task-badge">
      {rep && <span className="apt-repeat" title={rep}>↻ {rep}</span>}
      {leaf && <Effort task={task} onVote={onVote} />}
    </span>
  );
}

/** "★ 3.4": an effort (an average of estimates, or what a claim kept). */
function EffortValue({ value }: { value: number | null }) {
  const { t, lang } = useT();
  const text = value == null ? "–" : value.toLocaleString(lang, { maximumFractionDigits: 1 });
  return (
    <span className={"apt-effort" + (value == null ? " none" : "")}
          title={value == null ? t("apt_effort_none") : t("apt_effort_avg", { n: text })}>
      <span className="apt-star-on">★</span>{text}
    </span>
  );
}

/** A task's effort: the average of everyone's estimates. With `onVote`, a
 *  button: tapping it opens this user's own estimate, 0 to 5, to give,
 *  change or take back. */
function Effort({ task, onVote }: { task: AptTask; onVote?: (effort: number | null) => Promise<unknown> }) {
  const { t, tn, lang } = useT();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const btn = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLSpanElement>(null);
  useBackToClose(() => setOpen(false), open);
  useEffect(() => {
    if (!open) return;
    const down = (e: PointerEvent) => {
      const at = e.target as Node;
      if (!btn.current?.contains(at) && !pop.current?.contains(at)) setOpen(false);
    };
    document.addEventListener("pointerdown", down);
    return () => document.removeEventListener("pointerdown", down);
  }, [open]);
  if (!onVote) return <EffortValue value={task.effort} />;
  const vote = async (v: number | null) => {
    setBusy(true);
    try { await onVote(v); setOpen(false); } finally { setBusy(false); }
  };
  const avg = (task.effort ?? 0).toLocaleString(lang, { maximumFractionDigits: 1 });
  return (
    <>
      <button ref={btn} type="button" className={"ghost apt-effort-btn" + (task.my_vote == null ? "" : " voted")}
              title={t("apt_effort_tap")} aria-label={t("apt_effort_tap")} aria-expanded={open}
              onClick={(e) => { e.stopPropagation(); setOpen(!open); }}>
        <EffortValue value={task.effort} />
      </button>
      {open && (
        <Floating anchor={btn} ref={pop} className="apt-vote-pop" maxHeight={260}>
          <span className="apt-vote-head">{t("apt_effort_yours")}</span>
          <span className="apt-vote-row">
            {[0, 1, 2, 3, 4, 5].map((n) => (
              <button key={n} type="button" disabled={busy} aria-pressed={task.my_vote === n}
                      className={"apt-vote" + (task.my_vote === n ? " on" : "")} onClick={() => vote(n)}>
                {n}<span className="apt-star-on">★</span>
              </button>
            ))}
          </span>
          <span className="apt-vote-foot muted small">
            {task.votes ? tn("apt_effort_votes", task.votes, { avg }) : t("apt_effort_none")}
          </span>
          {task.my_vote != null && (
            <button type="button" className="ghost apt-vote-clear" disabled={busy} onClick={() => vote(null)}>
              {t("apt_effort_take_back")}
            </button>
          )}
        </Floating>
      )}
    </>
  );
}

/** A task: its icon, name and the task it is under (Finance's category form
 *  without the type and the archiving), how much work it is, and how often
 *  it comes: every N days or weeks from a first day, or every N months on a
 *  day of the month. */
function TaskForm({ task, tree, onSave, onCancel }: {
  task?: AptTask; tree: CatTree<AptTask>; onSave: (body: TaskBody) => void; onCancel: () => void;
}) {
  const { t } = useT();
  const [name, setName] = useState(task?.name ?? "");
  const [icon, setIcon] = useState(task?.icon ?? "");
  const [parent, setParent] = useState<number | null>(task?.parent_id ?? null);
  const [repeat, setRepeat] = useState<Repeat>(task?.repeat ?? "");
  const [every, setEvery] = useState(String(task?.repeat_every ?? 1));
  const [day, setDay] = useState(String(task?.repeat_day ?? new Date().getDate()));
  const [start, setStart] = useState(task?.start_date ?? today());
  const [description, setDescription] = useState(task?.description ?? "");
  const everyN = Number(every), dayN = Number(day);
  const everyOk = Number.isInteger(everyN) && everyN >= 1 && everyN <= 365;
  const dayOk = Number.isInteger(dayN) && dayN >= 1 && dayN <= 31;
  const ok = !!name.trim() && (!repeat || (everyOk && (repeat === "months" ? dayOk : !!start)));
  const unit = { days: "apt_unit_days", weeks: "apt_unit_weeks", months: "apt_unit_months" } as const;
  return (
    <form className="fin-form fin-cat-form apt-task-form" onSubmit={(e) => {
      e.preventDefault();
      if (!ok) return;
      onSave({
        name: name.trim(), icon, parent_id: parent, repeat, description: description.trim(),
        repeat_every: repeat ? everyN : 1,
        repeat_day: repeat === "months" ? dayN : null,
        start_date: repeat === "days" || repeat === "weeks" ? start : null,
      });
    }}>
      <div className="fin-field">{t("fin_icon")}<IconPicker value={icon} onChange={setIcon} /></div>
      <label>{t("fin_name")}<input value={name} maxLength={80} onChange={(e) => setName(e.target.value)} /></label>
      <div className="fin-cat-under">
        <label>{t("fin_parent")}
          <CategorySelect tree={tree} value={parent} onChange={setParent} empty="—" exclude={task?.id} />
        </label>
      </div>
      <label className="apt-desc">{t("apt_description")}
        <textarea rows={4} maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} />
      </label>
      <div className="apt-repeat-row">
        <label>{t("cal_repeat")}
          <select value={repeat} onChange={(e) => setRepeat(e.target.value as Repeat)}>
            {REPEATS.map((r) => <option key={r} value={r}>{t(r ? unit[r] : "apt_repeat_none")}</option>)}
          </select>
        </label>
        {repeat && (
          <label className="apt-num">{t("apt_every")}
            <input inputMode="numeric" value={every} aria-invalid={!everyOk} onChange={(e) => setEvery(e.target.value)} />
          </label>
        )}
        {repeat === "months" && (
          <label className="apt-num">{t("apt_day")}
            <input inputMode="numeric" value={day} aria-invalid={!dayOk} onChange={(e) => setDay(e.target.value)} />
          </label>
        )}
        {(repeat === "days" || repeat === "weeks") && (
          <label>{t("apt_from")}
            <input type="date" value={start} required onChange={(e) => setStart(e.target.value)} />
          </label>
        )}
      </div>
      {repeat && everyOk && (repeat !== "months" || dayOk) && (
        <p className="muted small apt-repeat-hint">
          {repeatText(t, { repeat, repeat_every: everyN, repeat_day: dayN })}
          {repeat === "weeks" && start && ", " + new Date(start + "T00:00:00").toLocaleDateString(undefined, { weekday: "long" })}
        </p>
      )}
      <FormButtons onCancel={onCancel} />
    </form>
  );
}
