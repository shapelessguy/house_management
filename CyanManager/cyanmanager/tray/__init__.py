"""CyanManager in the tray: the web API and the profile's services (as `serve`), with an
icon in the system tray to open the page, switch profile, start at login, restart or quit.

Qt's tray icon is the same on every OS (a StatusNotifierItem on KDE, the notification area
on Windows): what differs (starting at login) is the platform's `autostart`.

The server runs in a thread of its own; Qt has the main thread. Quitting (the menu, Ctrl+C,
SIGTERM at logout) stops the server, which stops the services and the admin helper.
"""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

import uvicorn

from cyanmanager.core.manager import CyanManager

log = logging.getLogger(__name__)
ICON = Path(__file__).resolve().parent.parent / "api" / "static" / "icon-256.png"


def setup_logging(log_file: Path) -> None:
    """To a file (started at login, nobody reads a console), and to the console if there is one."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [RotatingFileHandler(log_file, maxBytes=2_000_000, backupCount=3, encoding="utf-8")]
    if sys.stderr is not None:          # none under pythonw
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


class ServerThread:
    """`serve`, in a thread: the API and, with it, the services."""

    def __init__(self, cm: CyanManager, host: str, port: int):
        from cyanmanager.api.server import create_app
        self.url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}/"
        self.server = uvicorn.Server(uvicorn.Config(create_app(cm, run_services=True), host=host, port=port,
                                                    log_config=None))
        self.thread = threading.Thread(target=self._run, name="server", daemon=True)

    def _run(self) -> None:
        try:
            self.server.run()
        except SystemExit:          # uvicorn's way to say it did not start (the port taken...)
            pass

    def start(self, timeout: float = 180.0) -> None:
        """Returns once it answers (the services started: the admin helper's prompt may come
        first); raises if it ended instead (the port taken: CyanManager already running?)."""
        self.thread.start()
        end = time.monotonic() + timeout
        while not self.server.started:
            if not self.thread.is_alive():
                raise RuntimeError(f"the server did not start (is CyanManager already running on {self.url}?)")
            if time.monotonic() > end:
                raise RuntimeError("the server did not start in time")
            time.sleep(0.1)

    def stop(self, timeout: float = 30.0) -> None:
        self.server.should_exit = True
        self.thread.join(timeout)


def port_taken(host: str, port: int) -> bool:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1" if host in ("0.0.0.0", "") else host, port)) == 0


def restart_command(argv: list[str] | None = None, executable: str | None = None) -> list[str]:
    """The command this CyanManager was started with (python -m cyanmanager tray ...), to start it again."""
    argv = sys.argv if argv is None else argv
    return [executable or sys.executable, "-m", "cyanmanager", *argv[1:]]


def own_unit(command: list[str], cwd: str, systemd_run: str | None, now: float | None = None) -> list[str]:
    """`command` in a systemd user unit of its own, where there is systemd: a new session is not
    enough, the unit this one runs in (systemd-run's, the login's autostart) stops when this
    one ends, and kills what is left in it, the new CyanManager too. Its name is new each time:
    this one's unit is still there while it starts it."""
    if not systemd_run:
        return command
    unit = f"cyanmanager-tray-{int(time.time() if now is None else now)}"
    # stopped before OpenRGB's unit (services/lights): the lights go off through it at our end
    return [systemd_run, "--user", "--collect", "--quiet", f"--unit={unit}", "-p", f"WorkingDirectory={cwd}",
            "-p", "After=cyanmanager-openrgb.service", *command]


def start_again() -> None:
    """A new CyanManager, on its own (not this one's child: it outlives it), started once this
    one's server has let go of its port."""
    import shutil
    if os.name == "nt":
        flags = {"creationflags": 0x00000008 | 0x00000200}   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        command = restart_command()
    else:
        flags = {"start_new_session": True}
        command = own_unit(restart_command(), os.getcwd(), shutil.which("systemd-run"))
    subprocess.Popen(command, cwd=os.getcwd(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, **flags)


def run(cm: CyanManager, host: str = "127.0.0.1", port: int = 8765) -> int:
    from PySide6.QtCore import QObject, QTimer, Signal
    from PySide6.QtGui import QAction, QActionGroup, QIcon
    from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

    setup_logging(Path(cm.platform.config_dir) / "logs" / "cyanmanager.log")
    if port_taken(host, port):      # another CyanManager: its services must not start (and end) here
        log.error("CyanManager is already running on port %d", port)
        return 1
    server = ServerThread(cm, host, port)
    try:
        server.start()
    except RuntimeError as e:
        log.error("%s", e)
        return 1
    log.info("CyanManager running on %s", server.url)

    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("CyanManager")
    icon = QIcon(str(ICON))
    app.setWindowIcon(icon)
    tray = QSystemTrayIcon(icon)
    menu = QMenu()
    open_page = lambda: webbrowser.open(server.url)

    header = menu.addAction("CyanManager")
    header.setEnabled(False)
    menu.addAction("Open CyanManager", open_page)
    pages = []                  # the services' own pages (the hardware monitor's), while they run
    profiles = menu.addMenu("Profile")
    menu.addSeparator()
    login = None
    if cm.platform.autostart is not None:
        login = menu.addAction("Start at login")
        login.setCheckable(True)

        def set_login(on: bool) -> None:
            try:
                cm.platform.autostart.set(on)
            except Exception as e:
                log.error("start at login %s: %s", "on" if on else "off", e)
                tray.showMessage("CyanManager", f"Start at login not changed: {e}", QSystemTrayIcon.MessageIcon.Warning)
            login.setChecked(cm.platform.autostart.enabled())
        login.toggled.connect(lambda on: on != cm.platform.autostart.enabled() and set_login(on))
    admin = None
    if cm.platform.admin is not None:
        # the admin helper (Windows: moving windows of programs run as administrator, starting
        # those programs): with CyanManager or not, remembered on this PC; changed now
        admin = menu.addAction("Start as administrator")
        admin.setCheckable(True)

        class Notes(QObject):
            said = Signal(str)          # from the thread that waits for the OS's prompt
        notes = Notes()
        notes.said.connect(lambda text: tray.showMessage("CyanManager", text, QSystemTrayIcon.MessageIcon.Warning))
        changing = []

        def change_admin(on: bool) -> None:
            try:
                cm.set_admin(on)
            except Exception as e:
                log.error("start as administrator %s: %s", "on" if on else "off", e)
                notes.said.emit(f"Still {'without' if on else 'with'} administrator rights: {e}")
            finally:
                changing.clear()

        def set_admin(on: bool) -> None:
            if changing or on == cm.admin_at_start:
                return
            changing.append(on)
            threading.Thread(target=change_admin, args=(on,), name="admin mode", daemon=True).start()
        admin.toggled.connect(set_admin)
    menu.addSeparator()
    restarting = []

    def restart() -> None:
        restarting.append(True)
        app.quit()
    menu.addAction("Restart", restart)
    menu.addAction("Quit", app.quit)

    def switch(name: str) -> None:
        if name == cm.store.profile:
            return
        try:
            cm.store.switch(name)       # the services restart for it, as from the page
        except Exception as e:
            log.error("profile %s: %s", name, e)
            tray.showMessage("CyanManager", f"Profile not switched: {e}", QSystemTrayIcon.MessageIcon.Warning)

    def refresh() -> None:
        """What the menu shows, read again each time it opens (the page may have changed it)."""
        header.setText(f"CyanManager · {cm.store.profile}")
        for a in pages:
            menu.removeAction(a)
        pages.clear()
        for svc in cm.services.all():
            url = getattr(svc, "page", None)
            if url:
                a = QAction(f"Open {svc.name}", menu)
                a.triggered.connect(lambda _=False, u=url: webbrowser.open(u))
                menu.insertAction(profiles.menuAction(), a)
                pages.append(a)
        tray.setToolTip(f"CyanManager · {cm.store.profile}")
        profiles.clear()
        group = QActionGroup(profiles)
        for name in cm.store.list_profiles():
            a = QAction(name, profiles, checkable=True, checked=name == cm.store.profile)
            a.triggered.connect(lambda _=False, n=name: switch(n))
            group.addAction(a)
            profiles.addAction(a)
        if login is not None:
            login.blockSignals(True)
            login.setChecked(cm.platform.autostart.enabled())
            login.blockSignals(False)
        if admin is not None:
            st = cm.admin_state()
            admin.blockSignals(True)
            admin.setChecked(st["at_start"])
            admin.setEnabled(not changing)
            admin.setText("Start as administrator" + ("" if st["running"] == st["at_start"] else
                          " (running with it)" if st["running"] else " (running without it)"))
            admin.blockSignals(False)

    menu.aboutToShow.connect(refresh)
    refresh()
    tray.setContextMenu(menu)
    tray.activated.connect(lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger and open_page())
    tray.show()

    # Ctrl+C and SIGTERM (logout) quit as the menu does: Python runs their handlers only
    # between Qt's events, so a timer gives it the chance
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: app.quit())
    tick = QTimer()
    tick.timeout.connect(lambda: None)
    tick.start(300)
    try:
        app.exec()
    finally:
        tray.hide()
        log.info("CyanManager %s", "restarting" if restarting else "stopping")
        server.stop()
        if restarting:
            try:
                start_again()
            except Exception:
                log.exception("CyanManager did not start again")
    return 0
