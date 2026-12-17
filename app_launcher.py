"""Entry point used by PyInstaller to build "SF Migration Toolkit.exe" (PySide6 desktop app)."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from sfmig.desktop.app import main
    sys.exit(main())
