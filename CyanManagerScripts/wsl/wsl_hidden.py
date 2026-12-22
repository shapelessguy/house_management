"""Run wsl.exe with no window: its arguments are wsl.exe's, it ends when wsl.exe does.

    pythonw wsl_hidden.py -d Ubuntu-24.04 --exec sleep infinity     keep Ubuntu running
    pythonw wsl_hidden.py --shutdown                                  stop WSL (it may start again: wsl_stop.py)

wsl.exe always opens a console, and Windows gives consoles to Windows Terminal: started by
CyanManager it would show an empty terminal. CREATE_NO_WINDOW gives it a console nobody sees.
CyanManager's "WSL Ubuntu" starts with this (pythonw: no window for this script either) and stops
with wsl_stop.py.
"""
import subprocess
import sys

WSL = r"C:\Windows\System32\wsl.exe"

sys.exit(subprocess.run([WSL, *sys.argv[1:]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW).returncode)
