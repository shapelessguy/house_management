"""The Folder Icon window on Windows, the program Explorer's "Folder icon…" runs (folder_icon.py):
pythonw -m cyanmanager.platform.windows.folder_icon_window FOLDER."""
import sys

from ..common.folder_icon import run
from .folder_icon import WindowsFolderOps, folder_arg

if __name__ == "__main__":
    sys.exit(run(WindowsFolderOps(), [sys.argv[0], *map(folder_arg, sys.argv[1:])]))
