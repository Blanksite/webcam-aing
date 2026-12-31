"""Android USB ADB detection, reverse port-forwarding, and auto-launch helpers."""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

_CREATE_NO_WINDOW = 0x08000000 if platform.system().lower() == "windows" else 0


@dataclass(frozen=True)
class AdbDevice:
    """Represents a connected Android USB device reported by `adb devices -l`."""

    serial: str
    state: str  # "device", "unauthorized", "offline"
    model: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def find_adb_executable() -> Path | None:
    """Locate `adb.exe` on PATH or in standard Windows Android SDK folders."""
    on_path = shutil.which("adb")
    if on_path:
        return Path(on_path)

    candidates: list[Path] = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Android" / "Sdk" / "platform-tools" / "adb.exe")

    for env_key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        val = os.environ.get(env_key)
        if val:
            candidates.append(Path(val) / "platform-tools" / "adb.exe")

    candidates.extend(
        [
            Path(r"C:\platform-tools\adb.exe"),
            Path(r"C:\Android\platform-tools\adb.exe"),
            Path.home() / "scoop" / "shims" / "adb.exe",
        ]
    )

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def parse_adb_devices_output(output: str) -> list[AdbDevice]:
    """Parse `adb devices -l` output into structured AdbDevice records."""
    devices: list[AdbDevice] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        model = serial
        for token in parts[2:]:
            if token.startswith("model:"):
                model = token.split(":", 1)[1].replace("_", " ")
                break
        devices.append(AdbDevice(serial=serial, state=state, model=model))
    return devices


class UsbAdbManager:
    """Manages Android USB ADB reverse tunnel (`adb reverse tcp:PORT tcp:PORT`)."""

    def __init__(self, usb_port: int = 8444) -> None:
        self.usb_port = usb_port
        self.adb_path: Path | None = find_adb_executable()
        self.tunnel_active: bool = False
        self.active_serial: str | None = None
        self.last_message: str = ""

    def _run_adb(self, args: list[str], timeout: float = 6.0) -> subprocess.CompletedProcess[str]:
        if self.adb_path is None:
            self.adb_path = find_adb_executable()
        if self.adb_path is None:
            raise FileNotFoundError(
                "adb.exe tidak ditemukan. Install Android Platform Tools atau Android Studio."
            )
        return subprocess.run(
            [str(self.adb_path), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            creationflags=_CREATE_NO_WINDOW,
        )

    def list_devices(self) -> list[AdbDevice]:
        if self.adb_path is None:
            self.adb_path = find_adb_executable()
        if self.adb_path is None:
            return []
        try:
            proc = self._run_adb(["devices", "-l"], timeout=5.0)
            if proc.returncode == 0:
                return parse_adb_devices_output(proc.stdout)
        except Exception as exc:
            logger.debug("Gagal membaca perangkat ADB: %s", exc)
        return []

    def usb_phone_url(self) -> str:
        return f"http://localhost:{self.usb_port}/phone?mode=usb"

    def connect(
        self,
        serial: str | None = None,
        launch_browser: bool = True,
    ) -> tuple[bool, str]:
        """Set up `adb reverse` over USB and optionally open Webcam Aing directly on the phone."""
        devices = self.list_devices()
        if self.adb_path is None:
            self.last_message = (
                "ADB belum ditemukan di laptop. Install Android Platform Tools untuk mode USB."
            )
            return False, self.last_message

        if not devices:
            self.tunnel_active = False
            self.active_serial = None
            self.last_message = (
                "Belum ada HP Android terdeteksi lewat USB. Colok kabel data & aktifkan "
                "'USB Debugging' di Opsi Pengembang HP."
            )
            return False, self.last_message

        target: AdbDevice | None = None
        if serial:
            target = next((d for d in devices if d.serial == serial), None)
        if target is None:
            target = next((d for d in devices if d.state == "device"), devices[0])

        if target.state == "unauthorized":
            self.tunnel_active = False
            self.last_message = (
                f"HP ({target.serial}) belum diizinkan. Cek layar HP kamu lalu tekan "
                "'Izinkan / Allow USB Debugging'."
            )
            return False, self.last_message

        if target.state != "device":
            self.tunnel_active = False
            self.last_message = (
                f"Status HP ({target.model}) sedang '{target.state}'. Cabut dan colok ulang kabel USB."
            )
            return False, self.last_message

        port_spec = f"tcp:{self.usb_port}"
        try:
            proc = self._run_adb(["-s", target.serial, "reverse", port_spec, port_spec])
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout).strip()
                self.tunnel_active = False
                self.last_message = f"Gagal membuat tunnel USB ADB: {err}"
                return False, self.last_message
        except Exception as exc:
            self.tunnel_active = False
            self.last_message = f"Error menjalankan ADB reverse: {exc}"
            return False, self.last_message

        self.tunnel_active = True
        self.active_serial = target.serial

        launched_note = ""
        if launch_browser:
            try:
                open_proc = self._run_adb(
                    [
                        "-s",
                        target.serial,
                        "shell",
                        "am",
                        "start",
                        "-a",
                        "android.intent.action.VIEW",
                        "-d",
                        self.usb_phone_url(),
                    ]
                )
                if open_proc.returncode == 0:
                    launched_note = " Halaman Webcam Aing otomatis dibuka di browser HP!"
            except Exception:
                pass

        self.last_message = (
            f"Tunnel USB aktif untuk {target.model} ({target.serial}).{launched_note}"
        )
        return True, self.last_message

    def disconnect(self) -> None:
        if not self.tunnel_active or self.adb_path is None:
            self.tunnel_active = False
            self.active_serial = None
            return
        try:
            args = ["reverse", "--remove", f"tcp:{self.usb_port}"]
            if self.active_serial:
                args = ["-s", self.active_serial, *args]
            self._run_adb(args, timeout=3.0)
        except Exception:
            pass
        self.tunnel_active = False
        self.active_serial = None

    def status_dict(self) -> dict[str, object]:
        devices = self.list_devices()
        return {
            "adb_found": self.adb_path is not None,
            "adb_path": str(self.adb_path) if self.adb_path else None,
            "tunnel_active": self.tunnel_active,
            "active_serial": self.active_serial,
            "usb_port": self.usb_port,
            "usb_url": self.usb_phone_url(),
            "devices": [d.to_dict() for d in devices],
            "message": self.last_message,
        }
