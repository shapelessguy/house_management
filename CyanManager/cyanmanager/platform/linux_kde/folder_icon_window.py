"""The Folder Icon window on KDE, the program Dolphin's "Folder icon…" runs (folder_icon.py):
python -m cyanmanager.platform.linux_kde.folder_icon_window FOLDER."""
import sys

from ..common.folder_icon import run
from .folder_icon import KdeFolderOps

if __name__ == "__main__":
    sys.exit(run(KdeFolderOps(), sys.argv))
