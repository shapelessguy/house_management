"""The PC's screens and audio outputs, and what the profile calls them: each screen may have a
number (Screen 1, Screen 2...: PRIMARY_SCREEN_<n> makes it primary) and a role, one of the
profile's screen roles (desk, cinema by default: SHUTDOWN_MONITORS / TURN_ON_MONITORS, Power's,
turn the desk's off and on); each output a role, one of the profile's (speakers, headphones by
default: SPEAKERS / HEADPHONES switch to it).

Kept in the profile as
    "devices": {"screens": {<display id>: {"name": ..., "number": 1, "role": "desk"}},
                "audio":   {"linux":   {<output id>: {"name": ..., "role": "speakers"}},
                            "windows": {<output id>: {...}}},
                "roles":   ["speakers", "headphones", "tv"],
                "screen_roles": ["desk", "cinema"],
                "monitor_profiles": [{"name": "Gaming", "primary": <display id>,
                                      "screens": {<display id>: {"name": ..., "input": 3}}}]}
by id, so a screen or a pair of headphones not there now keeps its number or role (and is
listed, not connected). A number, or an output's role, belongs to one device at a time: giving
it to another swaps them. A screen role is shared: the desk is every screen on the desk.
A monitor profile is the screens as they were when it was saved: which one was primary, and
each monitor's input (DDC/CI); MONITORS_<NAME> puts them so again, then the windows where
its layout says (its own, if it has one: the manager's create_layout; else the default).

A screen's id is what the monitor says it is, the same on every OS, so the screens are
shared; an output's id is the OS's own (PipeWire's node, Windows' endpoint), so each OS
has its outputs, and the roles they play are the profile's. Each OS sees, swaps and
remembers only its own.
"""
from __future__ import annotations

import re
import threading
from typing import TYPE_CHECKING, Any

from .actions import Action

if TYPE_CHECKING:
    from .manager import CyanManager

DEFAULT_ROLES = ("speakers", "headphones")
DEFAULT_SCREEN_ROLES = ("desk", "cinema")
DESK = "desk"           # the screens the monitors' actions turn off and on
_ROLE = re.compile(r"^[a-z0-9][a-z0-9 _-]{0,31}$")
_PROFILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,31}$")


def profile_action(name: str) -> str:
    """The action that applies a monitor profile: "Gaming" -> MONITORS_GAMING."""
    return "MONITORS_" + role_action(name)


def role_action(role: str) -> str:
    """The action that switches to it: "speakers" -> SPEAKERS, "living room" -> LIVING_ROOM."""
    return re.sub(r"[^A-Za-z0-9]+", "_", role).strip("_").upper()


SECTION = "devices"


def one_list(audio: Any) -> bool:
    """The outputs saved as before, one list for every OS ({<output id>: {"role": ...}})."""
    return isinstance(audio, dict) and any(isinstance(v, dict) and {"name", "role"} & v.keys()
                                           for v in audio.values())


class Devices:
    def __init__(self, cm: "CyanManager"):
        self.cm = cm
        self._lock = threading.Lock()

    # ------------------------------------------------------------ what is there

    def _saved(self) -> dict[str, dict]:
        saved = self.cm.store.section(SECTION, None)
        if not isinstance(saved, dict):
            saved = self._from_old_settings()
        roles, screen_roles = saved.get("roles"), saved.get("screen_roles")
        audio = saved.get("audio")
        if one_list(audio):          # the OS that reads it first is the one that wrote it
            out = {**saved, "audio": {self.cm.platform.key: dict(audio)}}
            self.cm.store.put_section(SECTION, out)
            return self._saved()
        audio = {k: dict(v) for k, v in audio.items() if isinstance(v, dict)} if isinstance(audio, dict) else {}
        out = {"screens": {k: dict(v) for k, v in (saved.get("screens") or {}).items() if isinstance(v, dict)},
               "audio": audio, "roles": list(roles) if isinstance(roles, list) else list(DEFAULT_ROLES),
               "screen_roles": list(screen_roles) if isinstance(screen_roles, list) else list(DEFAULT_SCREEN_ROLES),
               "monitor_profiles": [dict(p) for p in saved.get("monitor_profiles") or []
                                    if isinstance(p, dict) and p.get("name")]}
        self._from_monitors_flag(out)
        self._from_screens_off(out)
        return out

    def _put(self, saved: dict) -> None:
        saved["audio"] = {k: v for k, v in sorted(saved["audio"].items()) if v}
        self.cm.store.put_section(SECTION, saved)

    def _part(self, saved: dict, kind: str) -> dict:
        """The screens, or this OS's outputs."""
        return saved["screens"] if kind == "screens" else saved["audio"].setdefault(self.cm.platform.key, {})

    def roles(self) -> list[str]:
        return self._saved()["roles"]

    def screen_roles(self) -> list[str]:
        return self._saved()["screen_roles"]

    def _outputs(self) -> list[dict]:
        audio = self.cm.platform.audio
        if audio is None:
            return []
        try:
            return audio.outputs()
        except Exception:
            return []

    def screens(self) -> list[dict]:
        """Every screen connected, then those the profile remembers that are not."""
        saved = self._saved()["screens"]
        out = [{"id": d.id, "name": d.name, "connector": d.connector, "primary": d.primary, "connected": True,
                "width": d.rect.width, "height": d.rect.height, "number": (saved.get(d.id) or {}).get("number"),
                "role": (saved.get(d.id) or {}).get("role")}
               for d in self.cm.displays()]
        seen = {s["id"] for s in out}
        out += [{"id": i, "name": v.get("name", i), "connector": "", "primary": False, "connected": False,
                 "width": None, "height": None, "number": v.get("number"), "role": v.get("role")}
                for i, v in saved.items() if i not in seen]
        return out

    def audio(self) -> list[dict]:
        """Every output there is now, then those the profile remembers that are not."""
        saved = self._part(self._saved(), "audio")
        out = [{"id": o["id"], "name": o["name"], "default": bool(o["default"]), "connected": True,
                "role": (saved.get(o["id"]) or {}).get("role")} for o in self._outputs()]
        seen = {o["id"] for o in out}
        out += [{"id": i, "name": v.get("name", i), "default": False, "connected": False, "role": v.get("role")}
                for i, v in saved.items() if i not in seen]
        return out

    def describe(self) -> dict[str, Any]:
        return {"screens": self.screens(), "audio": self.audio(), "roles": self.roles(),
                "screen_roles": self.screen_roles(), "has_audio": self.cm.platform.audio is not None,
                "monitor_profiles": [{**p, "action": profile_action(p["name"])}
                                     for p in self._saved()["monitor_profiles"]]}

    # ------------------------------------------------------------ naming them

    def _assign(self, kind: str, key: str, device_id: str, value: Any, name: str, unique: bool = True) -> None:
        """value None: the device has none (the default). unique: one device has it at a time."""
        with self._lock:
            saved = self._saved()
            part = self._part(saved, kind)
            old = (part.get(device_id) or {}).get(key)
            if value is not None and unique:
                for other_id, other in part.items():      # whoever had it takes this one's old value
                    if other_id != device_id and other.get(key) == value:
                        other[key] = old
            part[device_id] = {**part.get(device_id, {}), "name": name, key: value}
            for i in list(part):                          # what is not set is not kept
                part[i] = {k: v for k, v in part[i].items() if v is not None}
                if part[i].keys() <= {"name"}:
                    del part[i]
            self._put(saved)

    def set_screen_number(self, screen_id: str, number: int | None) -> dict:
        hit = next((s for s in self.screens() if s["id"] == screen_id), None)
        if hit is None:
            raise KeyError(f"no screen {screen_id!r}")
        if number is not None and (not isinstance(number, int) or number < 1):
            raise ValueError("a screen's number is 1 or more")
        self._assign("screens", "number", screen_id, number, hit["name"])
        return self.describe()

    def set_screen_role(self, screen_id: str, role: str | None) -> dict:
        """Its role (several screens may share one: the desk), or none."""
        hit = next((s for s in self.screens() if s["id"] == screen_id), None)
        if hit is None:
            raise KeyError(f"no screen {screen_id!r}")
        roles = self.screen_roles()
        if role is not None and role not in roles:
            raise ValueError(f"a screen's role is one of {', '.join(roles)}")
        self._assign("screens", "role", screen_id, role, hit["name"], unique=False)
        return self.describe()

    def monitors(self) -> list[dict] | None:
        """The connected screens SHUTDOWN_MONITORS / TURN_ON_MONITORS turn off and on: the desk's
        ({"connector", "name"}). None: every one (the OS's standby does them all), when every
        screen connected is on the desk, or no screen is."""
        screens = self.screens()
        if not any(s["role"] == DESK for s in screens):
            return None
        connected = [s for s in screens if s["connected"]]
        if all(s["role"] == DESK for s in connected):
            return None
        return [{"connector": s["connector"], "name": s["name"]} for s in connected
                if s["role"] == DESK and s["connector"]]

    # ------------------------------------------------------------ the monitors' inputs (DDC/CI)

    def _switcher(self):
        """The platform's Power backend, if it switches the monitors' inputs."""
        backend = self.cm.platform.backends.get("Power")
        return backend if hasattr(backend, "set_input") else None

    def _connected(self) -> list[dict]:
        return [{"connector": d.connector, "name": d.name, "id": d.id} for d in self.cm.displays()]

    def inputs(self) -> dict[str, dict]:
        """{screen id: {"current": 3, "choices": [{"value": 3, "name": "DVI-1"}]}}: the connected
        screens whose monitor answers DDC/CI (asked each time: they take a second)."""
        backend, screens = self._switcher(), self._connected()
        if backend is None or not screens:
            return {}
        found = backend.inputs([{"connector": s["connector"], "name": s["name"]} for s in screens])
        return {s["id"]: found[s["connector"]] for s in screens if s["connector"] in found}

    def set_input(self, screen_id: str, value: int) -> None:
        backend = self._switcher()
        if backend is None:
            raise ValueError("this platform does not switch the monitors' inputs")
        if not isinstance(value, int) or isinstance(value, bool) or not 0 < value < 256:
            raise ValueError("an input is a number from 1 to 255")
        screens = self._connected()
        hit = next((s for s in screens if s["id"] == screen_id), None)
        if hit is None:
            raise KeyError(f"no screen {screen_id!r} connected")
        backend.set_input([{"connector": s["connector"], "name": s["name"]} for s in screens], hit["connector"], value)

    # ------------------------------------------------------------ monitor profiles

    def _profile(self, saved: dict, name: str) -> dict | None:
        return next((p for p in saved["monitor_profiles"] if p["name"].casefold() == name.casefold()), None)

    def monitor_profile(self, name: str) -> dict | None:
        return self._profile(self._saved(), name)

    def monitor_profile_names(self) -> list[str]:
        return [p["name"] for p in self._saved()["monitor_profiles"]]

    def save_monitor_profile(self, name: str) -> dict:
        """The screens as they are now (the primary one, each monitor's input) kept as this profile:
        a new one, or the one of this name again."""
        name = str(name).strip()
        if not _PROFILE.match(name):
            raise ValueError(f"a profile's name is up to 32 letters, digits, spaces, - or _: {name!r}")
        connected = [d for d in self.cm.displays()]
        inputs = self.inputs()
        profile = {"name": name, "primary": next((d.id for d in connected if d.primary), None),
                   "screens": {d.id: {"name": d.name, **({"input": inputs[d.id]["current"]}
                                                         if inputs.get(d.id, {}).get("current") else {})}
                               for d in connected}}
        with self._lock:
            saved = self._saved()
            old = self._profile(saved, name)
            clash = next((p for p in saved["monitor_profiles"] if p is not old
                          and profile_action(p["name"]) == profile_action(name)), None)
            if clash:
                raise ValueError(f"{clash['name']} already has the action {profile_action(name)}")
            if old:
                saved["monitor_profiles"][saved["monitor_profiles"].index(old)] = profile
            else:
                saved["monitor_profiles"].append(profile)
            self._put(saved)
        return self.describe()

    def delete_monitor_profile(self, name: str) -> dict:
        with self._lock:
            saved = self._saved()
            hit = self._profile(saved, name)
            if hit is None:
                raise KeyError(f"no monitor profile {name!r}")
            saved["monitor_profiles"].remove(hit)
            self._put(saved)
        if any(n.casefold() == hit["name"].casefold() for n in self.cm.layouts()):
            self.cm.delete_layout(hit["name"])      # this OS's layout for it with it
        return self.describe()

    def apply_monitor_profile(self, name: str) -> dict:
        """Its primary screen first (a monitor switched to another input may leave the PC's
        screens), then each monitor's input; screens not connected now are skipped."""
        hit = self._profile(self._saved(), name)
        if hit is None:
            raise KeyError(f"no monitor profile {name!r}")
        connected = {d.id: d for d in self.cm.displays()}
        primary = hit.get("primary")
        if primary in connected and not connected[primary].primary:
            self.cm.set_primary([primary])
        backend = self._switcher()
        wanted = {i: v["input"] for i, v in (hit.get("screens") or {}).items() if v.get("input") and i in connected}
        if backend is not None and wanted:
            now = self.inputs()
            for i, value in wanted.items():
                if i in now and now[i]["current"] != value:
                    self.set_input(i, value)
        self.cm.monitor_profile_applied(hit["name"])
        return hit

    def set_audio_role(self, output_id: str, role: str | None) -> dict:
        hit = next((o for o in self.audio() if o["id"] == output_id), None)
        if hit is None:
            raise KeyError(f"no audio output {output_id!r}")
        roles = self.roles()
        if role is not None and role not in roles:
            raise ValueError(f"a role is one of {', '.join(roles)}")
        self._assign("audio", "role", output_id, role, hit["name"])
        return self.describe()

    @staticmethod
    def _clean_roles(roles: list[str]) -> list[str]:
        out: list[str] = []
        for r in roles:
            r = str(r).strip().casefold()
            if not _ROLE.match(r):
                raise ValueError(f"a role is up to 32 letters, digits, spaces, - or _: {r!r}")
            if r not in out:
                out.append(r)
        return out

    def set_screen_roles(self, roles: list[str]) -> dict:
        """The screen roles there are (as set_roles'): a screen whose role is no longer one loses it."""
        out = self._clean_roles(roles)
        with self._lock:
            saved = self._saved()
            saved["screen_roles"] = out
            for v in saved["screens"].values():
                if v.get("role") not in out:
                    v.pop("role", None)
            saved["screens"] = {i: v for i, v in saved["screens"].items() if v.keys() - {"name"}}
            self._put(saved)
        return self.describe()

    def set_roles(self, roles: list[str]) -> dict:
        """The roles there are (lower case, letters, digits, spaces, - and _): an output whose
        role is no longer one loses it."""
        out = self._clean_roles(roles)
        if len({role_action(r) for r in out}) < len(out):
            raise ValueError("two roles would have the same action")
        with self._lock:
            saved = self._saved()
            saved["roles"] = out
            saved["audio"] = {os_key: {i: v for i, v in part.items() if v.get("role") in out}
                              for os_key, part in saved["audio"].items()}    # every OS's
            self._put(saved)
        return self.describe()

    # ------------------------------------------------------------ using them

    def output_role(self) -> str | None:
        """The role of the default output now ("speakers", "headphones"), if it has one."""
        return next((o["role"] for o in self.audio() if o["default"]), None)

    def use_output(self, output_id: str) -> None:
        hit = next((o for o in self.audio() if o["id"] == output_id), None)
        if hit is None:
            raise KeyError(f"no audio output {output_id!r}")
        if not hit["connected"]:
            raise ValueError(f"{hit['name']} is not connected")
        if not hit["default"]:
            self.cm.platform.audio.set_output(output_id)

    def use_role(self, role: str) -> dict:
        hit = next((o for o in self.audio() if o["role"] == role), None)
        if hit is None:
            raise ValueError(f"no output is the {role}: choose one in Devices")
        if not hit["connected"]:
            raise ValueError(f"{hit['name']} (the {role}) is not connected")
        self.use_output(hit["id"])
        return hit

    def make_primary(self, number: int) -> list:
        hit = next((s for s in self.screens() if s["number"] == number), None)
        if hit is None:
            raise ValueError(f"no screen is Screen {number}: choose one in Devices")
        if not hit["connected"]:
            raise ValueError(f"{hit['name']} (Screen {number}) is not connected")
        return self.cm.set_primary([hit["id"]])

    def actions(self) -> list[Action]:
        saved = self._saved()
        out = [Action(role_action(r), f"Switch the audio output to the {r}.", lambda cm, a, r=r: self.use_role(r))
               for r in saved["roles"]]
        # from the profile only: asking the OS for its screens is slow, and this is asked often
        numbers = sorted({v.get("number") for v in saved["screens"].values() if v.get("number")} | {1, 2})
        out += [Action(f"PRIMARY_SCREEN_{n}", f"Make screen {n} the primary display.",
                       lambda cm, a, n=n: self.make_primary(n)) for n in numbers]
        out += [Action(profile_action(p["name"]), f"Monitor profile {p['name']}: its primary screen and inputs.",
                       lambda cm, a, name=p["name"]: self.apply_monitor_profile(name))
                for p in saved["monitor_profiles"]]
        return out

    # ------------------------------------------------------------ the old Devices service, Power's setting

    def _desk(self, saved: dict, on_desk) -> None:
        """Each screen (saved, or connected) on_desk(its entry) says is on the desk gets that role."""
        screens = saved["screens"]
        try:
            names = {d.id: d.name for d in self.cm.displays()}
        except Exception:
            names = {}
        for i in set(screens) | set(names):
            entry = screens.get(i) or {"name": names.get(i, i)}
            if on_desk(entry) and not entry.get("role"):
                screens[i] = {**entry, "role": DESK}
        if DESK not in saved["screen_roles"]:
            saved["screen_roles"].insert(0, DESK)

    def _from_monitors_flag(self, saved: dict) -> None:
        """The screens' "monitors": false (a screen the monitors' actions left be) as roles: the
        others are on the desk."""
        flagged = {i: v for i, v in saved["screens"].items() if "monitors" in v}
        if not flagged:
            return
        if any(v["monitors"] is False for v in flagged.values()):
            self._desk(saved, lambda e: e.get("monitors", True) is not False)
        for v in saved["screens"].values():
            v.pop("monitors", None)
        saved["screens"] = {i: v for i, v in saved["screens"].items() if v.keys() - {"name"}}
        self._put(saved)

    def _from_screens_off(self, saved: dict) -> None:
        """Power's old "Screens off" setting (the numbers of the screens SHUTDOWN_MONITORS turned
        off; empty: all of them) as the desk's screens; the setting dropped."""
        services = self.cm.store.section("services", {})
        power = services.get("Power") if isinstance(services, dict) else None
        settings = power.get("settings") if isinstance(power, dict) else None
        if not isinstance(settings, dict) or "Screens off" not in settings:
            return
        want = {int(n) for n in str(settings.pop("Screens off") or "").replace(",", " ").split() if n.isdigit()}
        if want:
            self._desk(saved, lambda e: e.get("number") in want)
            self._put(saved)
        self.cm.store.put_section("services", services)

    def _from_old_settings(self) -> dict:
        """What the Devices service's settings named (part of a name), matched to the devices
        there are now; kept, and the service's entry dropped."""
        old = (self.cm.store.get_services().get("Devices") or {}).get("settings") or {}
        saved: dict[str, dict] = {"screens": {}, "audio": {}, "roles": list(DEFAULT_ROLES)}
        audio = self._part(saved, "audio")
        if not old:
            return saved
        for role in DEFAULT_ROLES:
            want = str(old.get(role.capitalize()) or "").casefold()
            hit = next((o for o in self._outputs() if want and (want in o["name"].casefold()
                                                                   or want in o["id"].casefold())), None)
            if hit:
                audio[hit["id"]] = {"name": hit["name"], "role": role}
        from .displays import find_display
        displays = self.cm.displays()
        for n in (1, 2):
            for part in str(old.get(f"Screen {n}") or "").split(","):
                d = find_display(part, displays)
                if d is not None and d.id not in saved["screens"]:
                    saved["screens"][d.id] = {"name": d.name, "number": n}
                    break
        self._put(saved)
        services = self.cm.store.section("services", {})
        services.pop("Devices", None)
        self.cm.store.put_section("services", services)
        return saved
