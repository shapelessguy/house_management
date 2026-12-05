"""The PC's screens and audio outputs, and what the profile calls them: each screen may have a
number (Screen 1, Screen 2...: PRIMARY_SCREEN_<n> makes it primary), each output a role,
one of the profile's (speakers, headphones by default: SPEAKERS / HEADPHONES switch to it).

Kept in the profile as
    "devices": {"screens": {<display id>: {"name": ..., "number": 1}},
                "audio":   {"linux":   {<output id>: {"name": ..., "role": "speakers"}},
                            "windows": {<output id>: {...}}},
                "roles":   ["speakers", "headphones", "tv"]}
by id, so a screen or a pair of headphones not there now keeps its number or role (and is
listed, not connected). A number or a role belongs to one device at a time: giving it to
another swaps them.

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
_ROLE = re.compile(r"^[a-z0-9][a-z0-9 _-]{0,31}$")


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
        roles = saved.get("roles")
        audio = saved.get("audio")
        if one_list(audio):          # the OS that reads it first is the one that wrote it
            out = {**saved, "audio": {self.cm.platform.key: dict(audio)}}
            self.cm.store.put_section(SECTION, out)
            return self._saved()
        audio = {k: dict(v) for k, v in audio.items() if isinstance(v, dict)} if isinstance(audio, dict) else {}
        return {"screens": dict(saved.get("screens") or {}), "audio": audio,
                "roles": list(roles) if isinstance(roles, list) else list(DEFAULT_ROLES)}

    def _put(self, saved: dict) -> None:
        saved["audio"] = {k: v for k, v in sorted(saved["audio"].items()) if v}
        self.cm.store.put_section(SECTION, saved)

    def _part(self, saved: dict, kind: str) -> dict:
        """The screens, or this OS's outputs."""
        return saved["screens"] if kind == "screens" else saved["audio"].setdefault(self.cm.platform.key, {})

    def roles(self) -> list[str]:
        return self._saved()["roles"]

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
                "width": d.rect.width, "height": d.rect.height, "number": (saved.get(d.id) or {}).get("number")}
               for d in self.cm.displays()]
        seen = {s["id"] for s in out}
        out += [{"id": i, "name": v.get("name", i), "connector": "", "primary": False, "connected": False,
                 "width": None, "height": None, "number": v.get("number")}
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
                "has_audio": self.cm.platform.audio is not None}

    # ------------------------------------------------------------ naming them

    def _assign(self, kind: str, key: str, device_id: str, value: Any, name: str) -> None:
        with self._lock:
            saved = self._saved()
            part = self._part(saved, kind)
            old = (part.get(device_id) or {}).get(key)
            if value is not None:
                for other_id, other in part.items():      # whoever had it takes this one's old value
                    if other_id != device_id and other.get(key) == value:
                        other[key] = old
            part[device_id] = {**part.get(device_id, {}), "name": name, key: value}
            for i in [i for i, v in part.items() if v.get(key) is None]:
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

    def set_audio_role(self, output_id: str, role: str | None) -> dict:
        hit = next((o for o in self.audio() if o["id"] == output_id), None)
        if hit is None:
            raise KeyError(f"no audio output {output_id!r}")
        roles = self.roles()
        if role is not None and role not in roles:
            raise ValueError(f"a role is one of {', '.join(roles)}")
        self._assign("audio", "role", output_id, role, hit["name"])
        return self.describe()

    def set_roles(self, roles: list[str]) -> dict:
        """The roles there are (lower case, letters, digits, spaces, - and _): an output whose
        role is no longer one loses it."""
        out: list[str] = []
        for r in roles:
            r = str(r).strip().casefold()
            if not _ROLE.match(r):
                raise ValueError(f"a role is up to 32 letters, digits, spaces, - or _: {r!r}")
            if r not in out:
                out.append(r)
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
        return out

    # ------------------------------------------------------------ the old Devices service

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
