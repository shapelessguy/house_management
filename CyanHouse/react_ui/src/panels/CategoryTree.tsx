import { ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { useBackToClose } from "../backClose";
import { useT } from "../i18n";
import { usePhone } from "../narrow";
import { Floating } from "./Floating";
import { Icon, IconName } from "./icons";
import { CatIcon } from "./IconPicker";

/* A tree of named things with icons, as Finance's categories first had it:
 * cards a sub-item indented under its parent, dragged to reorder and nest
 * (CategoryCards), a dropdown that draws the icons (CategorySelect), the
 * sheet they open in (FinSheet) and a form's buttons (FormButtons). Used by
 * Finance's categories and the Apartment's tasks. */

/** What the tree needs of an item: `archived` ones (if any) wait in a
 *  drawer under the cards. */
export interface TreeItem {
  id: number;
  parent_id: number | null;
  name: string;
  icon: string;
  sort: number;
  archived?: boolean;
}

/** Categories in tree order (parents first, siblings by sort), each with
 *  its path ("Home › Rent") for lists and pickers. */
export function useCategoryTree<T extends TreeItem>(cats: T[]) {
  return useMemo(() => {
    const byId = new Map(cats.map((c) => [c.id, c]));
    const label = (c: T): string => {
      const parent = c.parent_id != null ? byId.get(c.parent_id) : undefined;
      return parent ? label(parent) + " › " + c.name : c.name;
    };
    const ordered: { cat: T; depth: number; label: string }[] = [];
    const walk = (parent: number | null, depth: number) => {
      cats.filter((c) => c.parent_id === parent).forEach((c) => {
        ordered.push({ cat: c, depth, label: label(c) });
        walk(c.id, depth + 1);
      });
    };
    walk(null, 0);
    const name = (id: number | null) => {
      const o = id == null ? undefined : ordered.find((x) => x.cat.id === id);
      return id == null ? null : o ? <><CatIcon icon={o.cat.icon} /> {o.label}</> : "?";
    };
    return { ordered, name };
  }, [cats]);
}

export type CatTree<T extends TreeItem> = ReturnType<typeof useCategoryTree<T>>;

/** One list over the page: a dialog on a wide screen, the whole screen with
 *  a back bar on a phone. Back closes it either way. `action` sits at the
 *  title's right (a "+" for a new one). */
export function FinSheet({ title, onClose, action, wide, bottom, children }: {
  title: string; onClose: () => void; action?: ReactNode; wide?: boolean;
  /** On a phone: a sheet over the bottom of the screen (at most 400px), not
   *  a whole page; a tap above it closes it. For something short to read. */
  bottom?: boolean;
  children: ReactNode;
}) {
  const { t } = useT();
  const narrow = usePhone();
  useBackToClose(onClose);
  if (narrow && bottom) return (
    <div className="modal-backdrop fin-bottom-backdrop" onClick={onClose}>
      <div className="fin-bottom-sheet" onClick={(e) => e.stopPropagation()}>
        <div className="fin-sheet-head">
          <h4>{title}</h4>
          {action}
          <button className="ghost icon-only" title={t("close")} aria-label={t("close")} onClick={onClose}>
            <Icon name="close" size={16} className="" />
          </button>
        </div>
        <div className="fin-sheet-body">{children}</div>
      </div>
    </div>
  );
  if (narrow) return (
    <div className="modal-backdrop settings-full">
      <div className="settings-full-page fin-sheet-page">
        <div className="fin-back-row">
          <button className="ghost back-bar" onClick={onClose}>
            <Icon name="left" size={16} className="back-bar-arrow" />
            <span className="back-bar-name">{title}</span>
          </button>
          {action}
        </div>
        <div className="fin-sheet-body">{children}</div>
      </div>
    </div>
  );
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className={"modal fin-sheet" + (wide ? " wide" : "")} onClick={(e) => e.stopPropagation()}>
        <div className="fin-sheet-head">
          <h4>{title}</h4>
          {action}
          <button className="ghost icon-only" title={t("close")} aria-label={t("close")} onClick={onClose}>
            <Icon name="close" size={16} className="" />
          </button>
        </div>
        <div className="fin-sheet-body">{children}</div>
      </div>
    </div>
  );
}

/** A form's buttons: Cancel and Save at the right, and — editing a category —
 *  Archive (or Restore) at the left. A form in its own sheet (a payment
 *  opened from the calendar) has Delete in Cancel's place: the sheet's
 *  close button cancels. Icons on a phone, icon and word on a wide screen. */
export function FormButtons({ onCancel, archive, onDelete, saveDisabled, note }: {
  onCancel: () => void; archive?: { archived: boolean; onClick: () => void }; onDelete?: () => void;
  /** Save greyed out (and not submitting) while the form isn't right. */
  saveDisabled?: boolean;
  /** Small text at the left, e.g. when it was last changed. */
  note?: ReactNode;
}) {
  const { t } = useT();
  const phone = usePhone();
  const button = (cls: string, icon: IconName, label: string, props: object) => (
    <button className={"fin-btn " + cls + (phone ? " icon-only" : "")} title={label} aria-label={label} {...props}>
      <Icon name={icon} size={phone ? 20 : 16} className="" />
      {!phone && <span>{label}</span>}
    </button>
  );
  return (
    <div className="fin-form-actions">
      {note && <span className="fin-form-note">{note}</span>}
      {archive && (archive.archived
        ? button("fin-btn-archive", "unarchive", t("fin_unarchive"), { type: "button", onClick: archive.onClick })
        : button("fin-btn-archive", "archive", t("fin_archive"), { type: "button", onClick: archive.onClick }))}
      <span className="fin-form-actions-end">
        {onDelete
          ? button("fin-btn-delete", "trash", t("delete"), { type: "button", onClick: onDelete })
          : button("fin-btn-cancel", "close", t("cancel"), { type: "button", onClick: onCancel })}
        {button("fin-btn-save", "tick", t("save"), { type: "submit", disabled: saveDisabled })}
      </span>
    </div>
  );
}

// A card's indent per level, and how far sideways a drag goes for one level.
const INDENT = 24;

type Row<T> = { cat: T; depth: number };
type Drop = { index: number; depth: number; min: number; max: number };

/** Depth-first rows under `parent`, each with its depth; `skip` leaves a
 *  category out with everything under it. */
function flatten<T extends TreeItem>(cats: T[], parent: number | null, depth: number, keep: (c: T) => boolean,
                 skip?: number): Row<T>[] {
  return cats.filter((c) => c.parent_id === parent && c.id !== skip && keep(c))
    .flatMap((c) => [{ cat: c, depth }, ...flatten(cats, c.id, depth + 1, keep, skip)]);
}

/** The categories as cards, a sub-category indented under its parent.
 *  Dragging one (with the mouse, or after a long press on a phone) takes it
 *  and everything under it along: up and down picks its place, sideways its
 *  level — the anchors on its gap show the levels it can take there (a
 *  category at the top, under the card above, or under one of that card's
 *  parents). Saved on drop. Archived ones (with whatever sits under them)
 *  wait in a closed drawer at the bottom. `form` is a card's edit form while
 *  it is open. */
export function CategoryCards<T extends TreeItem>({ cats, actions, form, onMove, badge, detail, onOpen }: {
  cats: T[]; actions?: (id: number) => ReactNode; form?: (cat: T) => ReactNode;
  /** Without it the cards only show (no dragging). */
  onMove?: (parent: number | null, ids: number[]) => Promise<unknown>;
  /** Drawn after a card's name (Finance: an account's or investment's initial). */
  badge?: (cat: T) => ReactNode;
  /** A smaller line under a card's name (the Apartment's tasks: their description). */
  detail?: (cat: T) => ReactNode;
  /** A tap on a card (not on a button in it): the Apartment's tasks, for a
   *  member, open its details. */
  onOpen?: (cat: T) => void;
}) {
  const { t } = useT();
  // The categories as moved, from the drop until the saved ones come back.
  const [moved, setMoved] = useState<T[] | null>(null);
  const [drag, setDrag] = useState<{ id: number; drop: Drop; top: number; height: number } | null>(null);
  const [drawer, setDrawer] = useState(false);
  const list = useRef<HTMLDivElement>(null);
  const cards = useRef(new Map<number, HTMLDivElement>());
  // While a drag is on, a finger moving must not scroll the page. Chrome
  // only waits for a touchmove listener that was there when the touch began,
  // so this one stays on the list for good and acts only during a drag.
  const dragging = useRef(false);
  useEffect(() => {
    const box = list.current;
    if (!box) return;
    const touchMove = (ev: TouchEvent) => { if (dragging.current && ev.cancelable) ev.preventDefault(); };
    box.addEventListener("touchmove", touchMove, { passive: false });
    return () => box.removeEventListener("touchmove", touchMove);
  }, []);

  const shown = moved ?? cats;
  const byId = new Map(shown.map((c) => [c.id, c]));
  const active = (c: T) => !c.archived;
  const rows = flatten(shown, null, 0, active);
  const dragged = drag ? [{ cat: byId.get(drag.id)!, depth: 0 }, ...flatten(shown, drag.id, 1, active)] : [];
  const draggedIds = new Set(dragged.map((r) => r.cat.id));
  // The drawer's: archived ones with nothing archived above them, each with all under it.
  const archivedTops = shown.filter((c) => {
    if (!c.archived) return false;
    for (let p = c.parent_id; p != null; p = byId.get(p)?.parent_id ?? null) if (byId.get(p)?.archived) return false;
    return true;
  });

  const startDrag = (e: React.PointerEvent, cat: T, depth: number) => {
    if (e.button !== 0 || (e.target as HTMLElement).closest("button, input, select, a, form")) return;
    const box = list.current, card = cards.current.get(cat.id);
    if (!box || !card) return;
    const id = e.pointerId, x0 = e.clientX, y0 = e.clientY, touch = e.pointerType !== "mouse";
    const grab = y0 - card.getBoundingClientRect().top;
    // It floats with everything under it: the gap is that tall.
    const under = flatten(shown, cat.id, 1, active);
    const last = under.length ? cards.current.get(under[under.length - 1].cat.id) : card;
    const height = (last ?? card).getBoundingClientRect().bottom - card.getBoundingClientRect().top;
    // The rows it can go between: everything but itself and what is under it.
    const others = flatten(shown, null, 0, active, cat.id);
    let drop: Drop | null = null;

    const project = (x: number, y: number) => {
      // Its gap: after every card whose middle is above the pointer.
      const index = others.filter((r) => {
        const b = cards.current.get(r.cat.id)?.getBoundingClientRect();
        return b && b.top + b.height / 2 < y;
      }).length;
      const prev = others[index - 1], next = others[index];
      const max = prev ? prev.depth + 1 : 0;
      const min = next ? next.depth : 0;
      const want = depth + Math.round((x - x0) / INDENT);
      const d = Math.min(max, Math.max(min, want));
      const r = box.getBoundingClientRect();
      const top = Math.min(Math.max(y - grab - r.top, 0), Math.max(r.height - height, 0));
      drop = { index, depth: d, min, max };
      setDrag({ id: cat.id, drop, top, height });
    };
    // Held near the top or bottom of the list's scrolling box, the box
    // scrolls by itself (faster nearer the edge), so a card can go anywhere.
    const scroller = (() => {
      for (let n = box.parentElement; n; n = n.parentElement)
        if (/(auto|scroll)/.test(getComputedStyle(n).overflowY) && n.scrollHeight > n.clientHeight) return n;
      return null;
    })();
    let at = { x: x0, y: y0 }, frame = 0;
    const EDGE = 56;
    const autoScroll = () => {
      frame = requestAnimationFrame(autoScroll);
      if (!scroller) return;
      const r = scroller.getBoundingClientRect();
      const up = at.y - r.top, down = r.bottom - at.y;
      const step = up < EDGE ? -Math.ceil((EDGE - Math.max(up, 0)) / 4)
        : down < EDGE ? Math.ceil((EDGE - Math.max(down, 0)) / 4) : 0;
      if (!step) return;
      const before = scroller.scrollTop;
      scroller.scrollTop += step;
      if (scroller.scrollTop !== before) project(at.x, at.y);
    };
    const begin = () => {
      dragging.current = true; project(x0, y0); navigator.vibrate?.(15);
      frame = requestAnimationFrame(autoScroll);
    };
    const timer = touch ? window.setTimeout(begin, 350) : 0;
    const move = (ev: PointerEvent) => {
      if (ev.pointerId !== id) return;
      if (!dragging.current) {
        if (Math.hypot(ev.clientX - x0, ev.clientY - y0) < (touch ? 8 : 4)) return;
        if (touch) { stop(); return; }   // moved before the long press: a scroll
        begin();
      }
      at = { x: ev.clientX, y: ev.clientY };
      project(ev.clientX, ev.clientY);
    };
    const noMenu = (ev: Event) => ev.preventDefault();
    const stop = () => {
      window.clearTimeout(timer);
      cancelAnimationFrame(frame);
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", up);
      document.removeEventListener("pointercancel", cancel);
      document.removeEventListener("contextmenu", noMenu);
      dragging.current = false;
      setDrag(null);
    };
    const up = (ev: PointerEvent) => {
      if (ev.pointerId !== id) return;
      stop();
      if (!drop) return;
      // Its new parent: the nearest card above one level up.
      const { index, depth: d } = drop;
      let parent: number | null = null;
      if (d > 0) for (let i = index - 1; i >= 0; i--) if (others[i].depth === d - 1) { parent = others[i].cat.id; break; }
      const before = others.slice(0, index).filter((r) => r.cat.parent_id === parent && r.depth === d).map((r) => r.cat.id);
      const after = others.slice(index).filter((r) => r.cat.parent_id === parent && r.depth === d).map((r) => r.cat.id);
      const ids = [...before, cat.id, ...after];
      const siblings = shown.filter((c) => c.parent_id === parent && active(c)).map((c) => c.id);
      if (parent === cat.parent_id && ids.join() === siblings.join()) return;
      setMoved(shown.map((c) => {
        const n = ids.indexOf(c.id);
        return n < 0 ? c : { ...c, parent_id: c.id === cat.id ? parent : c.parent_id, sort: n };
      }).sort((a, b) => a.sort - b.sort || a.id - b.id));
      onMove?.(parent, ids).finally(() => setMoved(null));
    };
    const cancel = (ev: PointerEvent) => { if (ev.pointerId === id) stop(); };
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", up);
    document.addEventListener("pointercancel", cancel);
    if (touch) document.addEventListener("contextmenu", noMenu);
  };

  // `hidden`: the dragged ones' own cards stay in the page while it floats
  // (a touch's events keep going to the card it began on).
  const card = (r: Row<T>, draggable: boolean, ghost = false, hidden = false) => (
    <div key={r.cat.id} className="fin-cat-row" style={{ paddingLeft: r.depth * INDENT, display: hidden ? "none" : undefined }}>
      {form?.(r.cat) || (
        <div ref={ghost ? undefined : (el) => { if (el) cards.current.set(r.cat.id, el); else cards.current.delete(r.cat.id); }}
             className={"fin-cat-card" + (draggable ? " draggable" : "") + (onOpen ? " openable" : "")}
             onPointerDown={draggable ? (e) => startDrag(e, r.cat, r.depth) : undefined}
             onClick={onOpen ? (e) => {
               if (!(e.target as HTMLElement).closest("button, input, select, a, form")) onOpen(r.cat);
             } : undefined}>
          <CatIcon icon={r.cat.icon} />
          {detail?.(r.cat)
            ? <span className="fin-cat-name fin-cat-name-2">{r.cat.name}<small className="fin-cat-detail">{detail(r.cat)}</small></span>
            : <span className="fin-cat-name">{r.cat.name}</span>}
          {badge?.(r.cat)}
          {actions && <span className="fin-cat-actions">{actions(r.cat.id)}</span>}
        </div>
      )}
    </div>
  );

  // Where it would land: a gap the size of its card, with an anchor for
  // every level it can take there, the picked one lit.
  const gap = drag && (
    <div key="gap" className="fin-cat-gap" style={{ height: drag.height }}>
      {Array.from({ length: drag.drop.max - drag.drop.min + 1 }, (_, i) => drag.drop.min + i).map((d) => (
        <span key={d} className={"fin-cat-anchor" + (d === drag.drop.depth ? " on" : "")} style={{ left: d * INDENT + 8 }} />
      ))}
      <span className="fin-cat-slot" style={{ left: drag.drop.depth * INDENT }} />
    </div>
  );
  // The gap goes before the drop.index-th card not being dragged.
  const body: ReactNode[] = [];
  let n = 0;
  for (const r of rows) {
    const hidden = draggedIds.has(r.cat.id);
    if (drag && !hidden && n++ === drag.drop.index) body.push(gap);
    body.push(card(r, !!onMove, false, hidden));
  }
  if (drag && n <= drag.drop.index) body.push(gap);

  return (
    <div className={"fin-cats" + (drag ? " dragging" : "")}>
      <div className="fin-cat-list-box" ref={list}>
        {body}
        {drag && (
          <div className="fin-cat-float" style={{ top: drag.top, left: drag.drop.depth * INDENT }}>
            {dragged.map((r) => card(r, false, true))}
          </div>
        )}
      </div>
      {archivedTops.length > 0 && (
        <div className="fin-drawer">
          <button className="fin-drawer-head" aria-expanded={drawer} onClick={() => setDrawer(!drawer)}>
            <span className="fin-drawer-icon" aria-hidden>🗄️</span>
            <span className="fin-drawer-label">{t("fin_archived_list")}</span>
            <span className="fin-drawer-count">{archivedTops.length}</span>
            <span className={"fin-drawer-caret" + (drawer ? " open" : "")} aria-hidden>▾</span>
          </button>
          {drawer && (
            <div className="fin-cats fin-archived">
              {archivedTops.flatMap((c) => [{ cat: c, depth: 0 }, ...flatten(shown, c.id, 1, () => true)])
                .map((r) => card(r, false))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** A category dropdown that draws each one's icon (a native <select> can only
 *  hold text): a button with the current one's icon and path, opening the
 *  tree of them all. `empty` names the no-category choice; `exclude` drops
 *  a category and everything under it (a category's own parent picker). */
export function CategorySelect<T extends TreeItem>({ tree, value, onChange, empty, exclude }: {
  tree: CatTree<T>; value: number | null; onChange: (id: number | null) => void; empty: ReactNode; exclude?: number;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLSpanElement>(null);
  useBackToClose(() => setOpen(false), open);
  useEffect(() => {
    if (!open) return;
    const down = (e: PointerEvent) => {
      const at = e.target as Node;
      if (!box.current?.contains(at) && !pop.current?.contains(at)) setOpen(false);
    };
    document.addEventListener("pointerdown", down);
    return () => document.removeEventListener("pointerdown", down);
  }, [open]);

  // tree.ordered is depth-first, so a category's descendants are the rows
  // right after it that sit deeper.
  const shown = useMemo(() => {
    const out: CatTree<T>["ordered"] = [];
    let skipDepth: number | null = null;
    for (const o of tree.ordered) {
      if (skipDepth != null && o.depth > skipDepth) continue;
      skipDepth = null;
      if (o.cat.id === exclude) { skipDepth = o.depth; continue; }
      out.push(o);
    }
    return out;
  }, [tree, exclude]);

  const pick = (id: number | null) => { onChange(id); setOpen(false); };
  return (
    <span className="fin-cat-select" ref={box}>
      <button type="button" ref={btn} className={"fin-cat-btn" + (open ? " active" : "")} onClick={() => setOpen(!open)}>
        {value == null ? <span className="muted">{empty}</span> : (() => {
          const o = tree.ordered.find((x) => x.cat.id === value);
          return o ? <><CatIcon icon={o.cat.icon} /><span className="fin-cat-btn-name" title={o.label}>{o.cat.name}</span></> : "?";
        })()}
        <span className="fin-caret" aria-hidden>▾</span>
      </button>
      {open && (
        <Floating anchor={btn} ref={pop} className="fin-cat-list">
          <button type="button" className={value == null ? "active" : ""} onClick={() => pick(null)}>
            <span className="muted">{empty}</span>
          </button>
          {shown.map((o) => (
            <button type="button" key={o.cat.id} className={o.cat.id === value ? "active" : ""}
                    style={{ paddingLeft: 8 + o.depth * 18 }} onClick={() => pick(o.cat.id)}>
              <CatIcon icon={o.cat.icon} /> {o.cat.name}
            </button>
          ))}
        </Floating>
      )}
    </span>
  );
}
