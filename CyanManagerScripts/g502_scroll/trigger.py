"""CyanManager trigger: the Logitech receiver (046D:C547, the G502's) plugged in (Windows).

check() is true once each time the receiver appears, a dock/KVM switch from the other PC
included; then "G502 scroll fix" runs g502_scroll.py off. Unlike speedy_mounted/trigger.py
it also fires when the receiver is already there at the first look: after a reboot from
Linux the wheel is still in hi-res mode.

    python trigger.py        says whether the receiver is plugged in now
"""
from __future__ import annotations

from g502_scroll import find_receiver

armed = True      # may it fire? seeing the receiver gone arms it, firing disarms it


def check() -> bool:
    global armed
    present = find_receiver() is not None
    if not present:
        if not armed:
            print("receiver gone: armed")
        armed = True
        return False
    if armed:
        armed = False
        print("receiver here: firing")
        return True
    return False


if __name__ == "__main__":
    print("receiver plugged in" if find_receiver() else "receiver not found")
