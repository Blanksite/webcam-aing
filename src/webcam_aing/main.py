"""CLI entrypoint for Webcam Aing (headless CLI or Windows System Tray mode)."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
import webbrowser

from webcam_aing.config import (
    ALLOWED_FIT_MODES,
    ALLOWED_FPS,
    ALLOWED_ROTATIONS,
    RESOLUTION_PRESETS,
    AppConfig,
    is_frozen,
)
from webcam_aing.server import WebcamAingServer


def parse_args(argv: list[str] | None = None) -> tuple[AppConfig, bool]:
    parser = argparse.ArgumentParser(
        prog="webcam-aing",
        description="Webcam Aing — Jadikan kamera HP sebagai virtual webcam di laptop Windows.",
    )
    parser.add_argument(
        "--dashboard-port",
        type=int,
        default=8080,
        help="Port HTTP untuk Dashboard laptop lokal (default: 8080)",
    )
    parser.add_argument(
        "--phone-port",
        type=int,
        default=8443,
        help="Port HTTPS untuk halaman kamera HP di Wi-Fi LAN (default: 8443)",
    )
    parser.add_argument(
        "--usb-port",
        type=int,
        default=8444,
        help="Port HTTP lokal untuk koneksi USB ADB reverse (default: 8444)",
    )
    parser.add_argument(
        "--resolution",
        choices=sorted(RESOLUTION_PRESETS.keys()),
        default="720p",
        help="Resolusi output awal virtual camera (default: 720p)",
    )
    parser.add_argument(
        "--fps",
        type=int,
        choices=list(ALLOWED_FPS),
        default=30,
        help="Target FPS awal virtual camera (default: 30)",
    )
    parser.add_argument(
        "--fit",
        choices=list(ALLOWED_FIT_MODES),
        default="cover",
        help="Mode penyesuaian aspek rasio: cover (penuh/crop) atau contain (letterbox)",
    )
    parser.add_argument(
        "--rotate",
        type=int,
        choices=list(ALLOWED_ROTATIONS),
        default=0,
        help="Rotasi manual awal dalam derajat searah jarum jam (default: 0)",
    )
    parser.add_argument(
        "--backend",
        default=None,
        help="Backend pyvirtualcam spesifik (mis. obs atau unitycapture)",
    )
    parser.add_argument(
        "--device",
        default=None,
        help="Nama device virtual camera spesifik (mis. 'Webcam Aing')",
    )
    parser.add_argument(
        "--tray",
        action="store_true",
        help="Jalankan dengan ikon Windows System Tray",
    )
    parser.add_argument(
        "--no-tray",
        action="store_true",
        help="Paksa mode terminal tanpa System Tray",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Jangan buka browser Dashboard secara otomatis",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Tampilkan log debug detail",
    )

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    config = AppConfig(
        dashboard_port=args.dashboard_port,
        phone_port=args.phone_port,
        usb_port=args.usb_port,
        resolution=args.resolution,
        fps=args.fps,
        fit_mode=args.fit,
        rotation=args.rotate,
        vcam_backend=args.backend,
        vcam_device=args.device,
        open_browser=not args.no_browser,
    )

    use_tray = (args.tray or is_frozen()) and not args.no_tray
    return config, use_tray


async def _run_server(config: AppConfig) -> None:
    server = WebcamAingServer(config)
    await server.start()

    print("\n" + "=" * 64, flush=True)
    print("  WEBCAM AING — Phone-to-Laptop Virtual Webcam (Wi-Fi + USB)", flush=True)
    print("=" * 64, flush=True)
    print(f"  Dashboard Laptop : {server.dashboard_url()}", flush=True)
    print(f"  Wi-Fi Kamera HP  : {server.phone_url()}", flush=True)
    print(f"  USB ADB Kamera   : {server.usb.usb_phone_url()}", flush=True)
    if server.vcam.is_open:
        print(
            f"  Virtual Camera   : {server.vcam.device_name} "
            f"({server.vcam.width}x{server.vcam.height} @ {server.vcam.fps} FPS)",
            flush=True,
        )
    else:
        print(f"  Virtual Camera   : BELUM AKTIF ({server.vcam.last_error})", flush=True)
    print("-" * 64, flush=True)
    print("  Tekan Ctrl+C untuk berhenti.", flush=True)
    print("=" * 64 + "\n", flush=True)

    if config.open_browser:
        webbrowser.open(server.dashboard_url())

    stop_event = asyncio.Event()

    def _request_stop(*_: object) -> None:
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _request_stop)
        except (ValueError, OSError):
            pass

    try:
        await stop_event.wait()
    finally:
        print("\nMenutup Webcam Aing...", flush=True)
        await server.stop()


def main(argv: list[str] | None = None) -> None:
    config, use_tray = parse_args(argv)
    if use_tray:
        from webcam_aing.tray import run_tray_app

        run_tray_app(config)
        return

    try:
        asyncio.run(_run_server(config))
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        print(f"\n[ERROR] Gagal menjalankan server: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
