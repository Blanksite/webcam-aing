"""Windows System Tray application wrapper for Webcam Aing."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import webbrowser
from pathlib import Path

import pystray
from PIL import Image, ImageDraw

from webcam_aing.config import AppConfig
from webcam_aing.server import WebcamAingServer

logger = logging.getLogger(__name__)


def create_tray_icon_image(size: int = 64, live: bool = False) -> Image.Image:
    """Draw a crisp camera-lens icon for the Windows System Tray and .ico bundle."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(2, size // 16)
    radius = max(6, size // 4)
    # Deep slate rounded badge with sky-blue border
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(14, 165, 233, 255) if not live else (16, 185, 129, 255),
    )

    inner_pad = max(4, size // 8)
    draw.rounded_rectangle(
        [inner_pad, inner_pad, size - inner_pad, size - inner_pad],
        radius=max(4, radius - 3),
        fill=(8, 16, 28, 255),
    )

    # Outer camera lens ring
    cx = cy = size // 2
    r_outer = int(size * 0.25)
    r_inner = int(size * 0.11)
    ring_color = (16, 185, 129, 255) if live else (56, 189, 248, 255)
    ring_w = max(2, size // 14)
    draw.ellipse(
        [cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer],
        outline=ring_color,
        width=ring_w,
    )
    draw.ellipse(
        [cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner],
        fill=ring_color,
    )

    # Status indicator LED in upper-right corner
    led_r = max(2, size // 12)
    led_x = int(size * 0.75)
    led_y = int(size * 0.25)
    led_color = (52, 211, 153, 255) if live else (251, 191, 36, 255)
    draw.ellipse(
        [led_x - led_r, led_y - led_r, led_x + led_r, led_y + led_r],
        fill=led_color,
    )
    return img


def save_app_ico(output_path: Path) -> Path:
    """Export a multi-resolution Windows .ico file for PyInstaller packaging."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    base = create_tray_icon_image(size=256, live=False)
    base.save(
        output_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return output_path


class _AsyncServerThread:
    """Runs WebcamAingServer inside a dedicated background asyncio thread."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.server = WebcamAingServer(config)
        self.loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._startup_error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name="webcam-aing-server", daemon=True)

    def start(self) -> None:
        self._thread.start()
        self._ready.wait(timeout=15.0)
        if self._startup_error is not None:
            raise RuntimeError(f"Gagal memulai server Webcam Aing: {self._startup_error}")

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self.loop = loop
        try:
            loop.run_until_complete(self.server.start())
        except BaseException as exc:
            self._startup_error = exc
            self._ready.set()
            return
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            try:
                loop.run_until_complete(self.server.stop())
            except Exception:
                logger.debug("Error saat menutup server di tray thread", exc_info=True)
            loop.close()

    def submit(self, coro: object) -> None:
        if self.loop is not None and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(coro, self.loop)  # type: ignore[arg-type]

    def stop(self) -> None:
        if self.loop is not None and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=6.0)


def run_tray_app(config: AppConfig) -> None:
    """Launch Webcam Aing with a Windows System Tray icon and background server."""
    runner = _AsyncServerThread(config)
    runner.start()
    server = runner.server

    if config.open_browser:
        webbrowser.open(server.dashboard_url())

    icon_standby = create_tray_icon_image(64, live=False)
    icon_live = create_tray_icon_image(64, live=True)
    stop_watcher = threading.Event()

    def _status_text(_: pystray.MenuItem) -> str:
        st = server.webrtc.stats.connection_state
        if st == "connected":
            mode = "USB" if server.webrtc.stats.transport == "usb" else "Wi-Fi"
            return f"Status: LIVE ({mode} · {server.webrtc.stats.actual_fps:.0f} FPS)"
        return "Status: Menunggu HP..."

    def _vcam_text(_: pystray.MenuItem) -> str:
        return f"Kamera: {server.vcam.device_name}"

    def _open_dashboard(icon: pystray.Icon, _: pystray.MenuItem) -> None:
        webbrowser.open(server.dashboard_url())

    def _connect_usb(icon: pystray.Icon, _: pystray.MenuItem) -> None:
        def _worker() -> None:
            ok, msg = server.usb.connect(launch_browser=True)
            try:
                icon.notify(msg, "Webcam Aing — USB ADB")
            except Exception:
                pass
            runner.submit(server.broadcast_state())

        threading.Thread(target=_worker, daemon=True).start()

    def _switch_camera(icon: pystray.Icon, _: pystray.MenuItem) -> None:
        next_facing = "user" if server.facing_mode == "environment" else "environment"
        runner.submit(server.apply_settings(facing_mode=next_facing, notify_phone=True))

    def _set_resolution(res: str):
        def _handler(icon: pystray.Icon, _: pystray.MenuItem) -> None:
            runner.submit(server.apply_settings(resolution=res, notify_phone=True))

        return _handler

    def _toggle_mirror(icon: pystray.Icon, _: pystray.MenuItem) -> None:
        runner.submit(server.apply_settings(flip_h=not server.flip_h, notify_phone=False))

    def _rotate_90(icon: pystray.Icon, _: pystray.MenuItem) -> None:
        runner.submit(server.apply_settings(rotation=(server.rotation + 90) % 360, notify_phone=False))

    def _quit(icon: pystray.Icon, _: pystray.MenuItem) -> None:
        stop_watcher.set()
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem(_status_text, None, enabled=False),
        pystray.MenuItem(_vcam_text, None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Buka Dashboard", _open_dashboard, default=True),
        pystray.MenuItem("Hubungkan via Kabel USB (ADB)", _connect_usb),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Ganti Kamera (Depan / Belakang)", _switch_camera),
        pystray.MenuItem(
            "Resolusi",
            pystray.Menu(
                pystray.MenuItem(
                    "720p HD",
                    _set_resolution("720p"),
                    checked=lambda _: server.resolution == "720p",
                    radio=True,
                ),
                pystray.MenuItem(
                    "1080p Full HD",
                    _set_resolution("1080p"),
                    checked=lambda _: server.resolution == "1080p",
                    radio=True,
                ),
            ),
        ),
        pystray.MenuItem(
            "Mirror (Flip Horizontal)",
            _toggle_mirror,
            checked=lambda _: server.flip_h,
        ),
        pystray.MenuItem("Putar 90°", _rotate_90),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Keluar", _quit),
    )

    tray_icon = pystray.Icon(
        name="WebcamAing",
        icon=icon_standby,
        title=f"Webcam Aing — {server.vcam.device_name}",
        menu=menu,
    )

    def _status_watcher() -> None:
        last_live = False
        while not stop_watcher.wait(1.5):
            is_live = server.webrtc.stats.connection_state == "connected"
            if is_live != last_live:
                last_live = is_live
                tray_icon.icon = icon_live if is_live else icon_standby
                tray_icon.title = (
                    f"Webcam Aing — LIVE ({server.vcam.device_name})"
                    if is_live
                    else f"Webcam Aing — {server.vcam.device_name}"
                )
            try:
                tray_icon.update_menu()
            except Exception:
                pass

    watcher_thread = threading.Thread(target=_status_watcher, daemon=True)
    watcher_thread.start()

    try:
        tray_icon.run()
    finally:
        stop_watcher.set()
        runner.stop()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    run_tray_app(AppConfig(open_browser=True))


if __name__ == "__main__":
    main()
