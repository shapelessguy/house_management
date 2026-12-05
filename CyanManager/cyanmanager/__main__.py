"""python -m cyanmanager <command>: the core from a terminal.

  scan                  applications of the profile, running or not, and the other open windows
  displays              the screens
  windows               every application window
  installed [text]      installed applications (filtered by text)
  apps                  the profile's applications, as saved
  add WINDOW_ID [NAME]  make an application of an open window and save it
  remove NAME           remove an application from the profile
  profile [NAME]        the profiles; with NAME, switch to it
  import FOLDER         copy the old CyanManager's configurations/*.json here (converted)
  link                  link applications to this OS's installed apps of the same name
  hotkeys               the profile's hotkeys
  actions               what a hotkey can do
  services              the services (hotkeys...): on or off in this profile
  service NAME on|off   turn one on or off in the profile
  admin-prompt on|off   whether the admin helper's start asks for the password (off: never;
                        anything running as you then gets admin rights without one)
  autostart on|off      whether CyanManager starts (in the tray) when you log in
  tray [--port N]       as serve, with an icon in the system tray (what starts at login)
  serve [--port N]      the web API (127.0.0.1) and the profile's services (--no-services: not them)
"""
from __future__ import annotations

import argparse
import json
import sys

from cyanmanager.build import build
from cyanmanager.platform import load_platform


def _rect(r) -> str:
    return f"{r.width}x{r.height}+{r.x}+{r.y}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cyanmanager", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true", help="print JSON")
    ap.add_argument("--platform", help="force a backend (fake, linux_kde, windows)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("scan", "displays", "windows", "apps", "hotkeys", "actions", "services"):
        sub.add_parser(c)
    p = sub.add_parser("installed"); p.add_argument("text", nargs="?", default="")
    p = sub.add_parser("add"); p.add_argument("window_id"); p.add_argument("name", nargs="?")
    p = sub.add_parser("remove"); p.add_argument("name")
    p = sub.add_parser("profile"); p.add_argument("name", nargs="?")
    p = sub.add_parser("import"); p.add_argument("folder"); p.add_argument("--overwrite", action="store_true")
    sub.add_parser("link")
    p = sub.add_parser("service"); p.add_argument("name"); p.add_argument("state", choices=("on", "off"))
    p = sub.add_parser("autostart"); p.add_argument("state", choices=("on", "off"))
    p = sub.add_parser("tray"); p.add_argument("--port", type=int, default=8765); p.add_argument("--host", default="127.0.0.1")
    p = sub.add_parser("admin-prompt"); p.add_argument("state", choices=("on", "off"))
    p = sub.add_parser("serve"); p.add_argument("--port", type=int, default=8765); p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--no-services", action="store_true")
    a = ap.parse_args(argv)

    cm = build(load_platform(a.platform))
    hotkeys = cm.services.get("Hotkeys")
    out = lambda obj: print(json.dumps(obj, indent=2, ensure_ascii=False))

    if a.cmd == "serve":
        import uvicorn
        from cyanmanager.api.server import create_app
        uvicorn.run(create_app(cm, run_services=not a.no_services), host=a.host, port=a.port)
        return 0

    if a.cmd == "tray":
        from cyanmanager.tray import run
        return run(cm, a.host, a.port)
    if a.cmd == "autostart":
        if cm.platform.autostart is None:
            print("this platform cannot start CyanManager at login", file=sys.stderr)
            return 1
        cm.platform.autostart.set(a.state == "on")
        print(f"start at login: {a.state}")
        return 0
    if a.cmd == "admin-prompt":
        if cm.platform.admin is None:
            print("this platform has no admin helper", file=sys.stderr)
            return 1
        try:
            print(cm.platform.admin.set_prompt(a.state == "on"))
        except RuntimeError as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    if a.cmd == "hotkeys":
        rows = hotkeys.describe()
        if a.json:
            return out(rows) or 0
        for h in rows:
            args = " ".join(f"{k}={v}" for k, v in h["args"].items())
            state = "" if h["status"] == "stopped" else f"  [{h['status']}{': ' + h['detail'] if h['detail'] else ''}]"
            print(f"{'' if h['enabled'] else '# '}{h['keys']:<22} {h['action']} {args}{state}")
        return 0
    if a.cmd == "services":
        rows = cm.services.describe()
        if a.json:
            return out(rows) or 0
        for r in rows:
            state = "on " if r["enabled"] else "off"
            extra = f"  [{r['why']}]" if not r["available"] else ""
            print(f"{state} {r['name']:<14} {r['description']}{extra}")
        return 0
    if a.cmd == "service":
        try:
            cm.services.get(a.name)
        except KeyError as e:
            print(e.args[0], file=sys.stderr)
            return 1
        cm.store.set_service(a.name, enabled=a.state == "on")
        print(f"{a.name}: {a.state} in profile {cm.store.profile} (a CyanManager already running: use its page, or restart it)")
        return 0
    if a.cmd == "actions":
        acts = [x.to_dict() for x in hotkeys.actions.values()]
        if a.json:
            return out(acts) or 0
        for x in acts:
            params = " ".join(f"<{p['name']}>" for p in x["params"])
            print(f"{x['name']} {params}\n    {x['description']}")
        return 0

    if a.cmd == "displays":
        ds = cm.displays()
        if a.json:
            return out([d.to_dict() for d in ds]) or 0
        for d in ds:
            print(f"{'*' if d.primary else ' '} {d.connector:<10} {_rect(d.rect):<22} x{d.scale:<5} {d.name}  [{d.id}]")
    elif a.cmd == "windows":
        r = cm.scan()
        wins = [w for s in r.apps for w in s.windows] + list(r.unmatched_windows)
        if a.json:
            return out([w.to_dict() for w in wins]) or 0
        for w in wins:
            print(f"{w.id}  {w.app_id or w.process_name:<28} {str(w.state):<10} {_rect(w.rect):<22} {w.title[:60]}")
    elif a.cmd == "scan":
        r = cm.scan()
        if a.json:
            return out(r.to_dict()) or 0
        names = {d.id: d.connector for d in r.displays}
        print(f"Profile '{cm.store.profile}' ({cm.store.config_dir})")
        print("\nApplications:")
        if not r.apps:
            print("  (none yet: add one with `add WINDOW_ID`)")
        for s in r.apps:
            state = "RUNNING" if s.running else ("down" if s.configured else "not set up for this OS")
            print(f"  {s.name:<24} {state:<8} pids={list(s.pids)}")
            for w in s.windows:
                print(f"      {names.get(w.display_id, '?'):<9} {str(w.state):<10} {_rect(w.rect):<22} {w.title[:50]}")
        print("\nOther windows (add one with `add ID`):")
        for w in r.unmatched_windows:
            print(f"  {w.id}  {w.app_id or w.process_name:<28} {names.get(w.display_id, '?'):<9} {w.title[:50]}")
    elif a.cmd == "installed":
        apps = [x for x in cm.installed_apps() if a.text.casefold() in (x.name + x.id).casefold()]
        if a.json:
            return out([x.to_dict() for x in apps]) or 0
        for x in apps:
            print(f"{x.name:<36} {x.id}")
    elif a.cmd == "apps":
        out({x.name: x.to_dict() for x in cm.store.list_apps()})
    elif a.cmd == "add":
        app = cm.app_from_window(a.window_id, a.name)
        print(f"Added '{app.name}':")
        out(app.to_dict())
    elif a.cmd == "profile":
        if a.name:
            cm.store.switch(a.name)
        for n in cm.store.list_profiles():
            print(("* " if n == cm.store.profile else "  ") + n)
    elif a.cmd == "import":
        from pathlib import Path
        dest = cm.store.profiles_dir
        for src in sorted(Path(a.folder).glob("*.json")):
            target = dest / src.name
            if target.exists() and not a.overwrite:
                print(f"  {src.name}: already here, skipped (--overwrite to replace)")
                continue
            target.write_bytes(src.read_bytes())
            print(f"  {src.name}: copied")
        current = cm.store.profile
        for name in cm.store.list_profiles():   # each one read (converted), linked and saved
            cm.store.switch(name)
            linked = cm.link_installed_apps()
            cm.store.put_apps([])
            print(f"  {name}: {len(cm.store.list_apps())} applications" + (f", linked here: {', '.join(linked)}" if linked else ""))
        cm.store.switch(current)
    elif a.cmd == "link":
        print("Linked:", ", ".join(cm.link_installed_apps()) or "nothing")
    elif a.cmd == "remove":
        if not cm.store.delete_app(a.name):
            print(f"No application named {a.name!r}", file=sys.stderr)
            return 1
        print(f"Removed '{a.name}'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
