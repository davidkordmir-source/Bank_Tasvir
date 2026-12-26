"""Entry point for the local Qt application, including the Windows GUI host."""

import os
from pathlib import Path
import sys
import traceback


def main():
    directory = Path(os.getenv("LOCALAPPDATA", Path.home())) / "BankTasvir"
    directory.mkdir(parents=True, exist_ok=True)
    os.environ["PROJ_NETWORK"] = "OFF"
    if sys.platform == "win32":
        libs = Path(__file__).resolve().parent / "runtime" / "Lib" / "site-packages"
        if (libs / "PySide6").is_dir():
            _dll_handles = [os.add_dll_directory(str(libs / name)) for name in ("PySide6", "shiboken6")]
            os.environ["QT_PLUGIN_PATH"] = str(libs / "PySide6" / "plugins")
        from bank.safety import local_output
        log = local_output(directory / "desktop.log")
        sys.stdout = sys.stderr = log.open("w", encoding="utf-8", buffering=1)
    try:
        from bank.desktop import run

        return run(directory)
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
