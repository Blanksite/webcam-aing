"""Application configuration for Webcam Aing (source & frozen .exe compatible)."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

RESOLUTION_PRESETS: dict[str, tuple[int, int]] = {
    "720p": (1280, 720),
    "1080p": (1920, 1080),
}

ALLOWED_FPS: tuple[int, ...] = (30, 60)
ALLOWED_FIT_MODES: tuple[str, ...] = ("cover", "contain")
ALLOWED_ROTATIONS: tuple[int, ...] = (0, 90, 180, 270)


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def default_resource_root() -> Path:
    """Resolve the read-only resource root containing the web/ directory."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "web").is_dir():
        return candidate
    return Path.cwd()


def default_data_dir() -> Path:
    """Resolve a writable directory for TLS certificates and runtime files."""
    if is_frozen():
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
        return base / "WebcamAing"
    return default_resource_root()


@dataclass
class AppConfig:
    """Runtime settings for the Webcam Aing server, virtual camera, audio, and USB ADB."""

    app_name: str = "Webcam Aing"
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = 8080
    phone_host: str = "0.0.0.0"
    phone_port: int = 8443
    usb_port: int = 8444
    resolution: str = "720p"
    fps: int = 30
    fit_mode: str = "cover"
    rotation: int = 0
    flip_h: bool = False
    flip_v: bool = False
    digital_zoom: float = 1.0
    audio_enabled: bool = False
    audio_device_id: int | None = None
    audio_gain: float = 1.0
    vcam_backend: str | None = None
    vcam_device: str | None = None
    open_browser: bool = True
    project_root: Path = field(default_factory=default_resource_root)
    data_dir: Path | None = None

    @property
    def width(self) -> int:
        return RESOLUTION_PRESETS[self.resolution][0]

    @property
    def height(self) -> int:
        return RESOLUTION_PRESETS[self.resolution][1]

    @property
    def web_dir(self) -> Path:
        return self.project_root / "web"

    @property
    def cert_dir(self) -> Path:
        base = self.data_dir if self.data_dir is not None else default_data_dir()
        return base / ".certs"
