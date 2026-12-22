"""The web API the page (and later the phone/CyanHouse) talks to.

Only on 127.0.0.1 for now: authentication comes with the services step.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, SecretStr

from cyanmanager.core.manager import ACTIVE, CyanManager
from cyanmanager.core.models import AppDefinition, FunctionDefinition, AppPlacement, Rect, WindowState
from cyanmanager.core.layout import desktops_needed, layout_key
from cyanmanager.core.placement import MODES
from cyanmanager.core.store import ProfileError
from .hotkeys import add_routes as add_hotkey_routes

STATIC = Path(__file__).parent / "static"
log = logging.getLogger(__name__)


class FromWindow(BaseModel):
    window_id: str
    name: str | None = None


class MoveWindow(BaseModel):
    window_id: str
    display_id: str
    mode: str = "keep"


class Primary(BaseModel):
    screens: list[str]      # by priority: the first connected one becomes primary


class WindowId(BaseModel):
    window_id: str


class WindowDesktop(BaseModel):
    window_id: str
    numbers: list[int] = []       # Ctrl+F<number>; empty: on all desktops


class Names(BaseModel):
    names: list[str] | None = None   # None: every application
    layout: str | None = None        # a monitor profile's layout, "default"; None: the one in use


class NewPassword(BaseModel):
    password: SecretStr


def which(layout: str | None):
    return ACTIVE if layout is None else layout


class DesktopNumber(BaseModel):
    number: int


class ServiceOn(BaseModel):
    enabled: bool


class SetWindow(BaseModel):
    window_id: str
    rect: dict | None = None      # {x, y, width, height}, logical pixels
    state: str | None = None      # normal, maximized, minimized, fullscreen
    activate: bool = True         # bring it to the front (false: the caller keeps the focus)
    on_top: bool | None = None    # kept above the other windows; None: left as it is


def create_app(cm: CyanManager, run_services: bool = False) -> FastAPI:
    """run_services: start the profile's services and the hotkeys with the server, and stop
    them with it.
    Here and not around uvicorn.run(): after a SIGTERM uvicorn sends the signal to itself
    again once shut down, so code after run() never runs, and the hotkeys' keys stayed held."""

    triggers = getattr(cm, "triggers", None)     # functions' triggers (triggers.py; build() adds it)

    @asynccontextmanager
    async def lifespan(_app):
        if run_services:
            try:        # before the services: they move windows and start programs through it
                await run_in_threadpool(cm.start_admin, True)
            except Exception as e:
                log.error("%s", e)
            await run_in_threadpool(cm.services.start_all)
            try:
                await run_in_threadpool(cm.hotkeys.start)
            except Exception as e:
                log.error("hotkeys: %s", e)
            if triggers is not None:
                await run_in_threadpool(triggers.start)
        try:
            yield
        finally:
            if run_services:
                await run_in_threadpool(cm.services.exiting)    # the lights off..., while all still run
                if triggers is not None:
                    await run_in_threadpool(triggers.stop)
                await run_in_threadpool(cm.hotkeys.stop)
                await run_in_threadpool(cm.services.stop_all)
                cm.stop_admin()

    app = FastAPI(title="CyanManager", version="0.1.0", lifespan=lifespan)

    def bad(e: Exception) -> HTTPException:
        return HTTPException(status_code=400, detail=str(e))

    @app.get("/", include_in_schema=False)
    def page():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})   # never an old page

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(STATIC / "favicon-32.png")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")   # icons, the app manifest

    # The password TYPE_PASSWORD types: set or cleared by another program on this PC, never read back.

    @app.get("/api/password")
    def has_password():
        return {"set": cm.password.is_set}

    @app.put("/api/password")
    def set_password(body: NewPassword):
        try:
            cm.password.set(body.password.get_secret_value())
        except ValueError as e:
            raise bad(e)
        return has_password()

    @app.delete("/api/password")
    def clear_password():
        cm.password.clear()
        return has_password()

    @app.get("/api/state")
    def state():
        return {"platform": cm.platform.name, "os": cm.platform.key, "profile": cm.store.profile,
                "profiles": cm.store.list_profiles(), "version": cm.store.version,
                "admin": cm.admin_state()}

    @app.get("/api/displays")
    async def displays():
        return [d.to_dict() for d in await run_in_threadpool(cm.displays)]

    @app.put("/api/displays/primary")
    async def set_primary(body: Primary):
        try:
            return [d.to_dict() for d in await run_in_threadpool(cm.set_primary, body.screens)]
        except ProfileError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/scan")
    async def scan():
        return (await run_in_threadpool(cm.scan)).to_dict()

    @app.get("/api/installed")
    async def installed(refresh: bool = False):
        return [a.to_dict() for a in await run_in_threadpool(cm.installed_apps, refresh)]

    @app.get("/api/icon")
    async def icon(app_id: str = "", exe: str = "", size: int = 48):
        """A program's icon, by app id (desktop entry...) and/or file: what /api/scan gives."""
        found = await run_in_threadpool(cm.icon, app_id, exe, size)
        if found is None:
            raise HTTPException(status_code=404, detail="no icon")
        data, mime = found
        return Response(data, media_type=mime, headers={"Cache-Control": "max-age=3600"})

    @app.get("/api/applications")
    def applications():
        return {a.name: a.to_dict() for a in cm.store.list_apps()}

    @app.put("/api/applications/{name}")
    def put_application(name: str, body: dict, rename_to: str | None = None):
        """Create or replace `name`; with rename_to, it is saved under that name instead."""
        try:
            new = AppDefinition.from_dict(rename_to or name, body)
            cm.save_app(new, old_name=name if rename_to else None)     # may wait for the password
        except (ProfileError, KeyError, TypeError, ValueError, RuntimeError) as e:
            raise bad(e)
        return {new.name: new.to_dict()}

    @app.delete("/api/applications/{name}")
    def delete_application(name: str):
        try:
            found = cm.delete_app(name)     # may wait for the password
        except (ProfileError, RuntimeError) as e:
            raise bad(e)
        if not found:
            raise HTTPException(status_code=404, detail=f"no application named {name!r}")
        return {"deleted": name}

    @app.post("/api/applications/{name}/icon/pick")
    async def pick_icon(name: str):
        """Opens the "Application icon" window on the PC's screen; answers once it is closed:
        {"icon": file name}, or {"icon": null} if cancelled."""
        from cyanmanager.platform.common.app_icon import pick
        if cm.store.get_app(name) is None:
            raise HTTPException(status_code=404, detail=f"no application named {name!r}")
        try:
            chosen = await run_in_threadpool(pick, cm.icons_dir, name)
            if chosen:
                cm.set_icon(name, chosen)
        except (ProfileError, RuntimeError) as e:
            raise bad(e)
        return {"icon": chosen}

    @app.delete("/api/applications/{name}/icon")
    def delete_icon(name: str):
        try:
            cm.set_icon(name, "")
        except ProfileError as e:
            raise bad(e)
        return {"icon": None}

    @app.get("/api/app_icons/{icon}")
    def app_icon(icon: str):
        p = cm.icon_file(icon)
        if p is None:
            raise HTTPException(status_code=404, detail="no such icon")
        return FileResponse(p, media_type="image/png", headers={"Cache-Control": "max-age=86400"})

    @app.post("/api/applications/{name}/start")
    async def start_application(name: str):
        try:
            spec = await run_in_threadpool(cm.start_app, name)
        except Exception as e:
            raise bad(e)
        return {"started": spec.to_dict()}

    @app.post("/api/applications/{name}/stop")
    async def stop_application(name: str):
        try:
            return await run_in_threadpool(cm.stop_app, name)
        except Exception as e:
            raise bad(e)

    @app.get("/api/functions")
    def functions():
        return {f.name: f.to_dict() for f in cm.store.list_functions()}

    @app.put("/api/functions/{name}")
    def put_function(name: str, body: dict, rename_to: str | None = None):
        """Create or replace `name`; with rename_to, it is saved under that name instead."""
        try:
            new = FunctionDefinition.from_dict(rename_to or name, body)
            cm.save_function(new, old_name=name if rename_to else None)     # may wait for the password
        except (ProfileError, KeyError, TypeError, ValueError, RuntimeError) as e:
            raise bad(e)
        return {new.name: new.to_dict()}

    @app.delete("/api/functions/{name}")
    def delete_function(name: str):
        try:
            found = cm.delete_function(name)     # may wait for the password
        except (ProfileError, RuntimeError) as e:
            raise bad(e)
        if not found:
            raise HTTPException(status_code=404, detail=f"no function named {name!r}")
        return {"deleted": name}

    @app.post("/api/functions/{name}/run")
    async def run_function(name: str):
        try:
            spec = await run_in_threadpool(cm.run_function, name)
        except Exception as e:
            raise bad(e)
        return {"ran": spec.to_dict()}

    @app.get("/api/triggers")
    def trigger_states():
        """Each running trigger: {script, interval, state, error, last_fired, fired}, by function."""
        return {} if triggers is None else triggers.describe()

    @app.get("/api/triggers/{name}/log", response_class=PlainTextResponse)
    def trigger_log(name: str):
        text = None if triggers is None else triggers.log(name)
        if text is None:
            raise HTTPException(status_code=404, detail=f"no trigger running for {name!r}")
        return text

    @app.post("/api/applications/from_window")
    async def from_window(body: FromWindow):
        try:
            new = await run_in_threadpool(cm.app_from_window, body.window_id, body.name)
        except ProfileError as e:
            raise bad(e)
        return {new.name: new.to_dict()}

    @app.post("/api/windows/move")
    async def move_window(body: MoveWindow):
        if body.mode not in MODES:
            raise bad(ValueError(f"mode must be one of {', '.join(MODES)}"))
        try:
            return await run_in_threadpool(cm.move_window, body.window_id, body.display_id, body.mode)
        except Exception as e:
            raise bad(e)

    @app.post("/api/windows/set")
    async def set_window(body: SetWindow):
        try:
            rect = Rect.from_dict(body.rect) if body.rect else None
            state = WindowState(body.state) if body.state else None
            if state == WindowState.CLOSED:
                raise ValueError("closed is a layout's state: to close a window, /api/windows/close")
            await run_in_threadpool(cm.set_window, body.window_id, rect, state, body.activate, body.on_top)
        except Exception as e:
            raise bad(e)
        return {"ok": True}

    @app.post("/api/windows/close")
    async def close_window(body: WindowId):
        try:
            await run_in_threadpool(cm.close_window, body.window_id)
        except Exception as e:
            raise bad(e)
        return {"ok": True}

    @app.post("/api/windows/desktop")
    async def window_desktop(body: WindowDesktop):
        try:
            await run_in_threadpool(cm.send_to_desktop, body.window_id, body.numbers)
        except Exception as e:
            raise bad(e)
        return {"ok": True}

    @app.post("/api/desktops/switch")
    async def switch_desktop(body: DesktopNumber):
        try:
            await run_in_threadpool(cm.switch_desktop, body.number)
        except Exception as e:
            raise bad(e)
        return {"ok": True}

    @app.post("/api/desktops/create")
    async def create_desktop():
        return {"number": await run_in_threadpool(cm.create_desktop)}

    @app.get("/api/layout")
    def layout(layout: str | None = None):
        """A layout (?layout=<monitor profile> or default; without: the one in use), and which
        there are: the default one, and those of the monitor profiles that have their own."""
        apps = cm.store.list_apps()
        try:
            shown = cm.active_layout() if layout is None else cm._layout_name(layout)
        except ProfileError as e:
            raise HTTPException(status_code=404, detail=str(e))
        key = layout_key(cm.platform.key, shown)      # this OS's layout: each OS has its own
        placed = [(a, a.placement_on(key)) for a in apps]
        return {"apps": [{"name": a.name, "placement": p.to_dict() if p else None} for a, p in placed],
                "desktops_needed": desktops_needed(apps, key),
                "layout": shown, "active": cm.active_layout(), "monitor_profile": cm.monitor_profile,
                "layouts": cm.layouts(), "monitor_profiles": cm.devices.monitor_profile_names()}

    @app.post("/api/layouts/{profile}")
    def create_layout(profile: str):
        """The monitor profile's own layout, a copy of the default one."""
        try:
            return {"layout": cm.create_layout(profile)}
        except ProfileError as e:
            raise bad(e)

    @app.delete("/api/layouts/{profile}")
    def delete_layout(profile: str):
        try:
            cm.delete_layout(profile)
        except ProfileError as e:
            raise bad(e)
        return {"ok": True}

    @app.put("/api/applications/{name}/placement")
    def put_placement(name: str, body: dict | None = None, layout: str | None = None):
        """The application's saved placement (in ?layout=, else the one in use); an empty body or null removes it."""
        try:
            p = AppPlacement.from_dict(body) if body else None
            new = cm.set_placement(name, p, which(layout))
        except (ProfileError, KeyError, TypeError, ValueError) as e:
            raise bad(e)
        return {new.name: new.to_dict()}

    @app.post("/api/layout/capture")
    async def capture_layout(body: Names):
        try:
            return {"saved": await run_in_threadpool(cm.capture_layout, body.names, which(body.layout))}
        except ProfileError as e:
            raise bad(e)

    @app.post("/api/layout/apply")
    async def apply_layout(body: Names):
        try:
            return await run_in_threadpool(cm.apply_layout, body.names, None, which(body.layout))
        except Exception as e:
            raise bad(e)

    @app.get("/api/services")
    def services():
        return cm.services.describe()

    @app.post("/api/services/{name}")
    async def service_on(name: str, body: ServiceOn):
        """On or off in the profile: it starts or stops at once."""
        try:
            await run_in_threadpool(cm.services.set_enabled, name, body.enabled)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))
        return cm.services.describe()

    @app.put("/api/services/{name}/settings")
    async def service_settings(name: str, body: dict):
        try:
            await run_in_threadpool(cm.services.set_settings, name, body)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return cm.services.describe()

    @app.post("/api/services/{name}/install")
    async def service_install(name: str):
        """pip-install its requirements.txt, in the background: describe() says "installing"."""
        try:
            cm.services.install(name)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))
        return cm.services.describe()

    @app.get("/api/devices")
    def devices():
        """The screens and the audio outputs, with their numbers and roles."""
        return cm.devices.describe()

    @app.get("/api/devices/inputs")
    def screen_inputs():
        """{screen id: {"current": 3, "choices": [{"value": 3, "name": "DVI-1"}]}}: the monitors'
        inputs, of those that answer DDC/CI."""
        return cm.devices.inputs()

    @app.put("/api/devices/screens/{screen_id:path}")
    def screen_number(screen_id: str, body: dict):
        """{"number": 1} (or null): this screen is Screen 1, whoever was takes its old number;
        {"role": one of the screen roles, or null} (several screens may share one);
        {"primary": true}: make it the primary screen now;
        {"input": 3}: the monitor to this input (DDC/CI's VCP 60: 1 VGA-1, 3 DVI-1, 15 DP-1...)."""
        try:
            if "input" in body:
                try:
                    cm.devices.set_input(screen_id, body["input"])
                except RuntimeError as e:
                    raise HTTPException(status_code=502, detail=str(e))
            if body.get("primary"):
                cm.set_primary([screen_id])
            if "number" in body:
                cm.devices.set_screen_number(screen_id, body["number"])
            if "role" in body:
                cm.devices.set_screen_role(screen_id, body["role"])
            return cm.devices.describe()
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except ProfileError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.put("/api/devices/monitor-profiles/{name}")
    def save_monitor_profile(name: str):
        """The screens as they are now (the primary one, each monitor's input) saved as this
        profile, new or again; its action is MONITORS_<NAME>."""
        try:
            return cm.devices.save_monitor_profile(name)
        except ValueError as e:
            raise bad(e)

    @app.delete("/api/devices/monitor-profiles/{name}")
    def delete_monitor_profile(name: str):
        try:
            return cm.devices.delete_monitor_profile(name)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))

    @app.post("/api/devices/monitor-profiles/{name}/apply")
    def apply_monitor_profile(name: str):
        """Its primary screen, then each monitor's input."""
        try:
            cm.devices.apply_monitor_profile(name)
            return cm.devices.describe()
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except (ValueError, ProfileError) as e:
            raise HTTPException(status_code=400, detail=str(e))
        except RuntimeError as e:
            raise HTTPException(status_code=502, detail=str(e))

    @app.put("/api/devices/screen-roles")
    def screen_roles(body: dict):
        """{"roles": ["desk", "cinema"]}: the roles a screen can have (desk: the monitors' actions)."""
        roles = body.get("roles")
        if not isinstance(roles, list):
            raise bad(ValueError('{"roles": [...]}'))
        try:
            return cm.devices.set_screen_roles(roles)
        except ValueError as e:
            raise bad(e)

    @app.put("/api/devices/roles")
    def audio_roles(body: dict):
        """{"roles": ["speakers", "headphones", "tv"]}: the roles an output can have."""
        roles = body.get("roles")
        if not isinstance(roles, list):
            raise bad(ValueError('{"roles": [...]}'))
        try:
            return cm.devices.set_roles(roles)
        except ValueError as e:
            raise bad(e)

    @app.put("/api/devices/audio/{output_id:path}")
    def audio_role(output_id: str, body: dict):
        """{"role": one of the roles, or null}, whoever had it takes this one's old role;
        {"default": true}: play through it now."""
        try:
            if body.get("default"):
                cm.devices.use_output(output_id)
            if "role" in body:
                cm.devices.set_audio_role(output_id, body["role"])
            return cm.devices.describe()
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/services/{name}/log", response_class=PlainTextResponse)
    def service_log(name: str):
        """Everything its last install said."""
        try:
            return cm.services.install_log(name)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))

    @app.get("/api/services/{name}/thumbnail")
    def service_thumbnail(name: str):
        """Its picture (thumbnail.png in its folder)."""
        try:
            path = cm.services.thumbnail(name)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))
        if path is None:
            raise HTTPException(status_code=404, detail=f"{name} has no thumbnail.png")
        return FileResponse(path, headers={"Cache-Control": "no-cache"})

    @app.post("/api/services/{name}/restart")
    async def service_restart(name: str):
        try:
            await run_in_threadpool(cm.services.restart, name)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))
        return cm.services.describe()

    @app.post("/api/profile/{profile}")
    def switch_profile(profile: str):
        try:
            cm.store.switch(profile)
        except ProfileError as e:
            raise bad(e)
        return state()

    add_hotkey_routes(app, cm)

    for service in cm.services.all():        # each service's own part of the API
        add = getattr(service, "add_routes", None)
        if add is not None:
            add(app)

    return app
