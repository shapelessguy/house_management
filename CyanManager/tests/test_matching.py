from cyanmanager.core.matching import assign_windows, window_score
from cyanmanager.core.models import AppDefinition, Matcher, ProcessInfo, Rect, WindowInfo


def win(title, app_id="", pid=1):
    return WindowInfo("id-" + title, title, app_id, pid, Rect(0, 0, 100, 100))


PY = ProcessInfo(1, "python3", "", ("python3", "/x/cyanSync.py", "phone"))


def test_empty_matcher_matches_nothing():
    assert window_score(Matcher(), win("a", "org.x"), None) == 0


def test_app_id_is_case_insensitive():
    assert window_score(Matcher(app_id="org.mozilla.Firefox"), win("t", "org.mozilla.firefox"), None) > 0


def test_title_keywords_include_and_exclude():
    m = Matcher(app_id="org.mozilla.firefox", title="^(?!.*Settings).*WhatsApp")
    assert window_score(m, win("WhatsApp — Firefox", "org.mozilla.firefox"), None) > 0
    assert window_score(m, win("WhatsApp Settings — Firefox", "org.mozilla.firefox"), None) == 0
    assert window_score(m, win("Inbox — Firefox", "org.mozilla.firefox"), None) == 0


def test_own_process_beats_app_id_and_titles_pick_among_them():
    m = Matcher(title="WhatsApp")
    assert window_score(m, win("WhatsApp Web"), own_pid=True) > 0
    assert window_score(m, win("Inbox"), own_pid=True) == 0
    assert window_score(m, win("WhatsApp Web")) == 0                    # not its process
    assert window_score(m, win("WhatsApp Web"), title_only=True) > 0    # nothing else to go by
    assert window_score(Matcher(), win("x"), own_pid=True) > window_score(Matcher(app_id="x"), win("x", "x"))


def test_more_specific_application_wins_the_window():
    browser = AppDefinition("Firefox", match={"linux": Matcher(app_id="org.mozilla.firefox")})
    whatsapp = AppDefinition("WhatsApp", match={"linux": Matcher(app_id="org.mozilla.firefox", title="WhatsApp")})
    w1, w2 = win("WhatsApp — Firefox", "org.mozilla.firefox"), win("Inbox — Firefox", "org.mozilla.firefox")
    assigned, unmatched = assign_windows([browser, whatsapp], "linux", [w1, w2], {})
    assert assigned == {"Firefox": [w2], "WhatsApp": [w1]} and unmatched == []


def test_matcher_of_another_os_is_ignored():
    app = AppDefinition("Firefox", match={"windows": Matcher(app_id="firefox")})
    assigned, unmatched = assign_windows([app], "linux", [win("t", "org.mozilla.firefox")], {})
    assert assigned["Firefox"] == [] and len(unmatched) == 1


def test_old_keywords_become_one_title_regex():
    m = Matcher.from_dict({"title_include": ["cyanmanager", "Visual Studio Code"], "title_exclude": ["(Settings)"]})
    assert window_score(m, win("hotkeys.py - cyanmanager - Visual Studio Code"), own_pid=True) > 0
    assert window_score(m, win("x.py - other - Visual Studio Code"), own_pid=True) == 0
    assert window_score(m, win("(Settings) cyanmanager - Visual Studio Code"), own_pid=True) == 0
    assert Matcher.from_dict({"title_include": ["a.b"]}).title == r"a\.b"
    assert window_score(Matcher(title="[unclosed"), win("[unclosed"), own_pid=True) == 0   # a bad regex matches nothing
    assert Matcher.from_dict({"title_include": [], "title_exclude": []}).title == ""
