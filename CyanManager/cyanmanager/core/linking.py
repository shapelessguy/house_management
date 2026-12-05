"""An application set up on another OS, given this OS's installed app of the same name. Pure."""
from __future__ import annotations

from .models import AppDefinition, InstalledApp, LaunchSpec, Matcher


def link_installed(app: AppDefinition, os_key: str, installed: list[InstalledApp]) -> bool:
    """Give an application with nothing for this OS the installed app of the same name
    (the entry it starts on another OS, else its own name), and the title regex it has
    there. Returns whether it was linked."""
    spec = app.launch.get(os_key)
    if (spec and (not spec.empty or spec.process)) or app.matcher(os_key).app_id:
        return False
    others = [k for k in sorted(app.launch) if k != os_key]
    names = {n.casefold() for n in [*(app.launch[k].entry for k in others), app.name] if n}
    hit = next((i for i in installed if i.name.casefold() in names), None)
    if hit is None:
        return False
    title = next((app.match[k].title for k in sorted(app.match) if k != os_key and app.match[k].title), "")
    app.match[os_key] = Matcher(app_id=hit.id, title=title)
    app.launch[os_key] = LaunchSpec(entry=hit.id)
    return True
