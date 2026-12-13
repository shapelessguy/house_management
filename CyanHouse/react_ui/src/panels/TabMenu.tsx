import { useEffect, useRef, useState } from "react";
import { useBackToClose } from "../backClose";
import { Icon, IconName } from "./icons";

export type MenuTab<K extends string> = { key: K; icon: IconName; tint?: string; label: string };

/** A tab's line icon in its own colour (`tint`), and white like the tab's
 *  name on the active tab's red (styles.css), where an emoji's own colours
 *  got lost. */
export function TabIcon({ name, tint, className = "tm-icon" }: { name: IconName; tint?: string; className?: string }) {
  return (
    <span className={className} aria-hidden style={tint ? { color: tint } : undefined}>
      <Icon name={name} size="1.15em" className="" />
    </span>
  );
}

/** A panel's tabs on a phone, as Media's: one button naming the current
 *  tab, and under it a list of all of them that slides down. A pick, a tap
 *  elsewhere or Back puts it away. */
export function TabMenu<K extends string>({ tabs, value, onChange }: {
  tabs: MenuTab<K>[]; value: K; onChange: (key: K) => void;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useBackToClose(() => setOpen(false), open);
  useEffect(() => {
    if (!open) return;
    const down = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", down);
    return () => document.removeEventListener("pointerdown", down);
  }, [open]);
  const cur = tabs.find((x) => x.key === value) ?? tabs[0];
  return (
    <div className="tab-menu" ref={box}>
      <button className={"tm-current" + (open ? " open" : "")} aria-expanded={open} onClick={() => setOpen(!open)}>
        <TabIcon name={cur.icon} tint={cur.tint} />
        <span className="tm-label">{cur.label}</span>
        <span className="tm-caret" aria-hidden>▾</span>
      </button>
      <div className={"tm-list" + (open ? " open" : "")}>
        {tabs.map((x) => (
          <button key={x.key} className={x.key === value ? "active" : ""}
                  onClick={() => { onChange(x.key); setOpen(false); }}>
            <TabIcon name={x.icon} tint={x.tint} />
            {x.label}
          </button>
        ))}
      </div>
    </div>
  );
}
