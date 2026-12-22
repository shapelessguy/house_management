"""What a hotkey (and later the API, the phone, the LLM) can make CyanManager do.

An action is logic: it calls the manager, which reaches the OS only through the
platform's ports. The old CyanManager's functions come back here one by one, under
the same names (ORDER, VOLUME_UP, LIGHTS_ON...), so the old profiles' hotkeys work
as each arrives; until then a binding to one is kept, and shown as not available.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from .manager import CyanManager


@dataclass(frozen=True)
class Param:
    """An action's argument, or a service's setting (then `default` is its value until set)."""
    name: str
    type: str = "string"          # "string", "integer", "number", "boolean" or "time" (HH:MM)
    description: str = ""
    required: bool = True
    default: Any = None
    choices: tuple = ()           # the values it may take, if only some

    def convert(self, v: Any) -> Any:
        """v as this parameter's type; ValueError if it cannot be."""
        try:
            if self.type == "integer":
                v = int(v)
            elif self.type == "number":
                v = float(v)
            elif self.type == "boolean":
                v = v if isinstance(v, bool) else str(v).strip().casefold() in ("1", "true", "yes", "on")
            elif self.type == "time":
                h, m = str(v).strip().split(":")
                if not (0 <= int(h) < 24 and 0 <= int(m) < 60):
                    raise ValueError
                v = f"{int(h):02d}:{int(m):02d}"
            else:
                v = str(v)
        except (TypeError, ValueError):
            raise ValueError(f"{self.name} must be a {self.type}")
        if self.choices and v not in self.choices:
            raise ValueError(f"{self.name} must be one of {', '.join(map(str, self.choices))}")
        return v

    def to_dict(self) -> dict:
        return {"name": self.name, "type": self.type, "description": self.description, "required": self.required,
                "default": self.default, "choices": list(self.choices)}

    def schema(self) -> dict:
        """As JSON Schema (a language model's tool parameters)."""
        t = {"integer": "integer", "number": "number", "boolean": "boolean"}.get(self.type, "string")
        out = {"type": t, "description": self.description}
        if self.choices:
            out["enum"] = list(self.choices)
        return out


@dataclass(frozen=True)
class Action:
    name: str
    description: str
    run: Callable[["CyanManager", dict], Any] = field(repr=False)
    params: tuple[Param, ...] = ()
    group: str = ""               # where it comes from, for lists: "CyanManager", "Devices", a service's name
    hotkey_only: bool = False     # only a key pressed here runs it: not the API, the phone or a language model

    def check(self, args: dict) -> dict:
        """The arguments, converted to their types; ValueError if one is missing or wrong."""
        out = {}
        for p in self.params:
            v = args.get(p.name)
            if v is None or v == "":
                if p.required:
                    raise ValueError(f"{self.name} needs {p.name}")
                continue
            try:
                out[p.name] = p.convert(v)
            except ValueError as e:
                raise ValueError(f"{self.name}: {e}")
        return out

    def to_dict(self) -> dict:
        return {"name": self.name, "description": self.description, "params": [p.to_dict() for p in self.params],
                "group": self.group, "hotkey_only": self.hotkey_only}

    def tool(self) -> dict:
        """As an OpenAI-style function tool, for a language model to call."""
        return {"type": "function", "function": {
            "name": self.name, "description": self.description,
            "parameters": {"type": "object", "properties": {p.name: p.schema() for p in self.params},
                           "required": [p.name for p in self.params if p.required]}}}


def default_actions() -> dict[str, Action]:
    actions = [
        Action("ORDER", "Put every application of the layout where it is saved (Apply layout).",
               lambda cm, a: cm.apply_layout()),
        Action("ORDER_APP", "Put one application where the layout saves it.",
               lambda cm, a: cm.apply_layout([a["app"]]),
               (Param("app", description="the application's name in the profile"),)),
        Action("SAVE_LAYOUT", "Save where every running application of the profile is now.",
               lambda cm, a: cm.capture_layout()),
        Action("SWITCH_DESKTOP", "Go to a virtual desktop.",
               lambda cm, a: cm.switch_desktop(a["number"]),
               (Param("number", "integer", "the desktop's number, as in Ctrl+F<number>"),)),
        Action("PRIMARY_SCREEN", "Make a screen the primary one: the first of the list that is connected.",
               lambda cm, a: cm.set_primary(a["screens"]),
               (Param("screens", description="screens by priority, comma separated (name, id or port)"),)),
        Action("RUN_FUNCTION", "Run one of the profile's functions (its command for this OS).",
               lambda cm, a: cm.run_function(a["function"]),
               (Param("function", description="the function's name in the profile"),)),
        Action("SWITCH_PROFILE", "Switch to another profile.",
               lambda cm, a: cm.store.switch(a["profile"]),
               (Param("profile", description="the profile's name"),)),
    ]
    return {a.name: a for a in actions}
