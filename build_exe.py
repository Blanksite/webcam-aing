"""Build standalone Windows desktop executable (WebcamAing.exe) with PyInstaller."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from webcam_aing.tray import save_app_ico


def main() -> None:
    root = Path(__file__).resolve().parent
    ico_path = root / "assets" / "webcam-aing.ico"
    save_app_ico(ico_path)
    print(f"[1/2] Ikon aplikasi dibuat: {ico_path}")

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name",
        "WebcamAing",
        "--icon",
        str(ico_path),
        "--paths",
        str(root / "src"),
        "--add-data",
        f"{root / 'web'};web",
        "--collect-all",
        "pyvirtualcam",
        "--collect-all",
        "av",
        "--collect-all",
        "aiortc",
        "--collect-all",
        "_sounddevice_data",
        "--collect-all",
        "pystray",
        "--hidden-import",
        "pystray._win32",
        str(root / "src" / "webcam_aing" / "exe_entry.py"),
    ]

    print("[2/2] Menjalankan PyInstaller...")
    proc = subprocess.run(cmd, cwd=root)
    if proc.returncode != 0:
        sys.exit(proc.returncode)

    exe_path = root / "dist" / "WebcamAing" / "WebcamAing.exe"
    print(f"\nSelesai! File executable siap di: {exe_path}")


if __name__ == "__main__":
    main()
