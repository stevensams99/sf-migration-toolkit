"""Select multiple files (or a folder) from the computer with a native dialog.

Falls back to typing paths in the terminal when no GUI is available (servers, WSL without X).
"""
from __future__ import annotations

from typing import List

FILETYPES = [
    ("All supported", "*.xlsx *.xlsm *.xls *.xlsb *.ods *.csv *.tsv *.txt *.json *.xml *.pdf *.docx "
                      "*.zip *.jpg *.jpeg *.png *.gif *.bmp *.tif *.tiff *.mp4 *.mov *.avi *.mp3 *.wav"),
    ("Excel", "*.xlsx *.xlsm *.xls *.xlsb *.ods"),
    ("CSV / Text", "*.csv *.tsv *.txt"),
    ("Documents", "*.pdf *.docx"),
    ("Images / Video", "*.jpg *.jpeg *.png *.gif *.bmp *.tif *.tiff *.mp4 *.mov *.avi"),
    ("All files", "*.*"),
]


def pick_files(title: str = "Select source data files", folder: bool = False) -> List[str]:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if folder:
            d = filedialog.askdirectory(title=title)
            paths = [d] if d else []
        else:
            paths = list(filedialog.askopenfilenames(title=title, filetypes=FILETYPES))
        root.destroy()
        return paths
    except Exception:
        print("No GUI available. Enter file or folder paths, one per line (empty line to finish):")
        paths = []
        while True:
            line = input("> ").strip().strip('"')
            if not line:
                break
            paths.append(line)
        return paths
