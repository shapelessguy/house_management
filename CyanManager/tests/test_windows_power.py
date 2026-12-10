"""Windows' Start&Shutdown backend, on Windows itself."""
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

# in a process of its own: the bug was a crash of the whole process, not an exception
RESTARTS = """
import gc
from cyanmanager.platform.windows.power import WindowsPower, _handlers
p = WindowsPower()
for _ in range(10):
    p.watch_session_end(lambda: None, lambda: None)
    gc.collect()
p.unwatch_session_end()
assert not _handlers, _handlers
print("ok")
"""


def test_watching_the_session_end_again_does_not_crash():
    # a profile switch restarts Start&Shutdown: the window class kept calling the first,
    # freed, window procedure and CreateWindowExW crashed the process
    r = subprocess.run([sys.executable, "-X", "faulthandler", "-c", RESTARTS],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr


def test_a_screen_windows_does_not_show_is_skipped_not_an_error():
    # DDC/CI: a screen of the profile that is not there (unplugged, another PC's) is said in the log
    from cyanmanager.platform.windows import ddc
    ddc.set_power([{"connector": r"\\.\DISPLAY99", "name": "gone"}], False)
