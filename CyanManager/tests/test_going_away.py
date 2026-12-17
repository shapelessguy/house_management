"""What CyanManager does as it ends (services/power: going_away; core/services: exiting)."""
from cyanmanager.services.power.service import PowerService


def power(cm, monkeypatch):
    p = PowerService(cm, None, None)
    done = []
    monkeypatch.setattr(p, "_pc_lights", lambda on: done.append(("pc", on)))
    monkeypatch.setattr(p, "_strips", lambda c: done.append(("strips", c)))
    monkeypatch.setattr(p, "_primary_back", lambda: done.append(("primary",)))
    monkeypatch.setattr(p, "_tv_off", lambda: done.append(("tv", "off")))
    return p, done


def test_lights_then_tv_off_once(cm, monkeypatch):
    p, done = power(cm, monkeypatch)
    p._session_ending()
    assert sorted(done[:3]) == [("pc", False), ("primary",), ("strips", "off")] and done[3] == ("tv", "off")
    p.on_exit()                                     # CyanManager's own end, after the session's
    assert len(done) == 4


def test_called_off_it_goes_away_again_next_time(cm, monkeypatch):
    p, done = power(cm, monkeypatch)
    p._session_ending()
    p._session_kept()
    done.clear()
    p.on_exit()
    assert ("tv", "off") in done and ("primary",) not in done     # Screen 1: only at the session's end


def test_exiting_runs_on_exit_of_running_services_only(cm):
    calls = []

    class S:
        def __init__(self, name, running):
            self.name, self.running = name, running

        def on_exit(self):
            calls.append(self.name)
    cm.services._services = {"a": S("a", True), "b": S("b", False)}
    cm.services.exiting()
    assert calls == ["a"]



def test_own_systemd_unit():
    from cyanmanager.platform.common.programs import own_systemd_unit
    base = "0::/user.slice/user-1000.slice/user@1000.service/app.slice/"
    assert own_systemd_unit(base + "cyanmanager-tray.service\n") == "cyanmanager-tray.service"
    assert own_systemd_unit(base + "app-konsole-1234.scope") is None
    assert own_systemd_unit("") is None
