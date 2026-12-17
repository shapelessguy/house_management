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



class FakePrompt:
    shown: list = []

    def __init__(self, *a):
        FakePrompt.shown.append(("up", a[1]))

    def close(self):
        FakePrompt.shown.append(("down",))


def asking(cm, monkeypatch):
    import cyanmanager.services.power.prompt as prompt
    FakePrompt.shown = []
    monkeypatch.setattr(prompt, "PromptProcess", FakePrompt)
    p = PowerService(cm, None, None)
    done = []
    monkeypatch.setattr(p, "_tv_off", lambda: done.append("tv off"))
    monkeypatch.setattr(p, "_idle", lambda a: done.append(a))
    monkeypatch.setattr(p, "_fading", lambda now: done.append("fade"))
    return p, done


def test_the_question_comes_before_when_idle_and_the_tv(cm, monkeypatch):
    from cyanmanager.services.power import service as power_mod
    p, done = asking(cm, monkeypatch)
    p._since = 1000.0
    p._ask(1031, "Shutdown")
    assert FakePrompt.shown[0][0] == "up" and FakePrompt.shown[0][1].startswith("Shutdown\n") and done == []
    p._asking(1031 + 60, "Shutdown")                     # still counting
    assert done == []
    p._asking(1031 + power_mod.IDLE_PROMPT, "Shutdown")   # nobody: the TV off, then the action
    assert FakePrompt.shown[-1] == ("down",) and done == ["tv off", "shutdown"]


def test_lower_volume_starts_after_the_question(cm, monkeypatch):
    from cyanmanager.services.power import service as power_mod
    p, done = asking(cm, monkeypatch)
    p._since = 1000.0
    p._ask(1031, "Lower volume")
    p._asking(1031 + power_mod.IDLE_PROMPT, "Lower volume")
    assert done == ["tv off", "fade"] and p._fade_next is not None


def test_someone_there_closes_it_and_nothing_happens(cm, monkeypatch):
    p, done = asking(cm, monkeypatch)
    p._since = 1000.0
    p._ask(1031, "Sleep")
    p._since = 1040.0                                    # the mouse moved (tick)
    p._asking(1041, "Sleep")
    assert FakePrompt.shown[-1] == ("down",) and done == [] and p.loop_every == PowerService.loop_every


def test_a_key_in_the_window_is_someone_there(cm):
    p = PowerService(cm, None, None)
    p.backend = type("B", (), {"input_idle": lambda self: 0.4})()
    assert p._typed()
    p.backend = type("B", (), {"input_idle": lambda self: 30.0})()
    assert not p._typed()
    p.backend = type("B", (), {})()                       # the OS cannot say
    assert not p._typed()
