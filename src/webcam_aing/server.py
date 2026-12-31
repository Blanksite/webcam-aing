"""Multi-listener aiohttp server: Dashboard (HTTP), Wi-Fi Phone (HTTPS), and USB ADB Phone (HTTP)."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import struct
from typing import Any

import qrcode
import qrcode.image.svg
from aiohttp import WSMsgType, web

from webcam_aing.audio_out import AudioOutputManager
from webcam_aing.certs import create_ssl_context, ensure_self_signed_cert
from webcam_aing.config import (
    ALLOWED_FIT_MODES,
    ALLOWED_FPS,
    ALLOWED_ROTATIONS,
    RESOLUTION_PRESETS,
    AppConfig,
)
from webcam_aing.network import NetworkInterface, list_lan_interfaces
from webcam_aing.usb_adb import UsbAdbManager
from webcam_aing.virtual_cam import (
    FitMode,
    VideoTransform,
    VirtualCameraManager,
    list_registered_windows_virtual_cams,
)
from webcam_aing.webrtc_handler import WebRTCReceiver

logger = logging.getLogger(__name__)

USB_PKT_VIDEO_JPEG = 0x01
USB_PKT_AUDIO_PCM16 = 0x02


def render_qr_svg(url: str) -> str:
    """Render a crisp inline SVG QR code for the given pairing URL."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode("utf-8")


class WebcamAingServer:
    """Coordinates Dashboard, Wi-Fi HTTPS Phone, USB HTTP Phone, Audio, and Virtual Camera."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.interfaces: list[NetworkInterface] = list_lan_interfaces()
        self.selected_ip: str = self.interfaces[0].ip

        self.resolution: str = config.resolution
        self.fps: int = config.fps
        self.fit_mode: FitMode = config.fit_mode  # type: ignore[assignment]
        self.facing_mode: str = "environment"

        self.rotation: int = config.rotation
        self.flip_h: bool = config.flip_h
        self.flip_v: bool = config.flip_v
        self.zoom: float = config.digital_zoom
        self.torch: bool = False
        self.phone_capabilities: dict[str, Any] = {
            "torch": False,
            "zoom_supported": False,
            "zoom_min": 1.0,
            "zoom_max": 4.0,
        }

        self.vcam = VirtualCameraManager(
            width=config.width,
            height=config.height,
            fps=config.fps,
            fit_mode=self.fit_mode,
            transform=VideoTransform(
                rotation=self.rotation,
                flip_h=self.flip_h,
                flip_v=self.flip_v,
                digital_zoom=self.zoom,
            ),
            backend=config.vcam_backend,
            device=config.vcam_device,
        )
        self.audio = AudioOutputManager(
            device_id=config.audio_device_id,
            enabled=config.audio_enabled,
            gain=config.audio_gain,
        )
        self.usb = UsbAdbManager(usb_port=config.usb_port)
        self.webrtc = WebRTCReceiver(
            vcam=self.vcam,
            audio_out=self.audio,
            on_state_change=self.broadcast_state,
        )

        self._dashboard_sockets: set[web.WebSocketResponse] = set()
        self._phone_sockets: set[web.WebSocketResponse] = set()
        self._stats_task: asyncio.Task[None] | None = None

        self._dashboard_runner: web.AppRunner | None = None
        self._phone_runner: web.AppRunner | None = None
        self._usb_runner: web.AppRunner | None = None

    def phone_url(self, ip: str | None = None) -> str:
        target_ip = ip or self.selected_ip
        return f"https://{target_ip}:{self.config.phone_port}/phone"

    def dashboard_url(self) -> str:
        return f"http://{self.config.dashboard_host}:{self.config.dashboard_port}"

    def _sync_vcam_zoom(self) -> None:
        """Use hardware zoom on phone when supported, otherwise digital zoom on laptop."""
        if self.phone_capabilities.get("zoom_supported"):
            self.vcam.update_transform(digital_zoom=1.0)
        else:
            self.vcam.update_transform(digital_zoom=self.zoom)

    def build_state_payload(self) -> dict[str, Any]:
        return {
            "type": "state",
            "app_name": self.config.app_name,
            "phone_url": self.phone_url(),
            "selected_ip": self.selected_ip,
            "interfaces": [iface.to_dict() for iface in self.interfaces],
            "settings": {
                "resolution": self.resolution,
                "width": self.vcam.width,
                "height": self.vcam.height,
                "fps": self.fps,
                "fit_mode": self.fit_mode,
                "facing_mode": self.facing_mode,
                "rotation": self.rotation,
                "flip_h": self.flip_h,
                "flip_v": self.flip_v,
                "zoom": round(self.zoom, 2),
                "torch": self.torch,
                "preview_enabled": self.webrtc.preview_enabled,
                "audio_enabled": self.audio.enabled,
            },
            "phone_capabilities": self.phone_capabilities,
            "vcam": {
                "open": self.vcam.is_open,
                "device_name": self.vcam.device_name,
                "backend": self.vcam.backend_name,
                "error": self.vcam.last_error,
                "available_devices": list_registered_windows_virtual_cams(),
            },
            "audio": self.audio.status_dict(),
            "usb": self.usb.status_dict(),
            "phone_ws_connected": len(self._phone_sockets) > 0,
            "stream": self.webrtc.stats.snapshot(),
        }

    async def broadcast_state(self) -> None:
        payload = json.dumps(self.build_state_payload())
        await self._broadcast_raw(self._dashboard_sockets, payload)
        await self._broadcast_raw(self._phone_sockets, payload)

    async def _send_phone_command(self, action: str, data: dict[str, Any] | None = None) -> None:
        message = json.dumps({"type": "command", "action": action, "data": data or {}})
        await self._broadcast_raw(self._phone_sockets, message)

    async def _broadcast_raw(
        self,
        sockets: set[web.WebSocketResponse],
        payload: str,
    ) -> None:
        dead: list[web.WebSocketResponse] = []
        for ws in list(sockets):
            if ws.closed:
                dead.append(ws)
                continue
            try:
                await ws.send_str(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            sockets.discard(ws)

    async def _stats_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(0.5)
                if self._dashboard_sockets or self._phone_sockets:
                    await self.broadcast_state()
        except asyncio.CancelledError:
            return

    async def apply_settings(
        self,
        *,
        resolution: str | None = None,
        fps: int | None = None,
        fit_mode: str | None = None,
        facing_mode: str | None = None,
        rotation: int | None = None,
        flip_h: bool | None = None,
        flip_v: bool | None = None,
        zoom: float | None = None,
        torch: bool | None = None,
        preview_enabled: bool | None = None,
        audio_enabled: bool | None = None,
        notify_phone: bool = False,
    ) -> None:
        reconfig_needed = False
        phone_cmd_data: dict[str, Any] = {}

        if resolution in RESOLUTION_PRESETS and resolution != self.resolution:
            self.resolution = resolution
            reconfig_needed = True
            phone_cmd_data["resolution"] = self.resolution

        if fps in ALLOWED_FPS and fps != self.fps:
            self.fps = fps
            reconfig_needed = True
            phone_cmd_data["fps"] = self.fps

        if fit_mode in ALLOWED_FIT_MODES and fit_mode != self.fit_mode:
            self.fit_mode = fit_mode  # type: ignore[assignment]
            self.vcam.reconfigure(fit_mode=self.fit_mode)

        if facing_mode in ("user", "environment"):
            if facing_mode != self.facing_mode:
                self.facing_mode = facing_mode
                if facing_mode == "user":
                    self.torch = False
                phone_cmd_data["facing_mode"] = self.facing_mode

        if rotation is not None:
            norm_rot = int(rotation) % 360
            if norm_rot in ALLOWED_ROTATIONS:
                self.rotation = norm_rot
                self.vcam.update_transform(rotation=self.rotation)

        if flip_h is not None:
            self.flip_h = bool(flip_h)
            self.vcam.update_transform(flip_h=self.flip_h)

        if flip_v is not None:
            self.flip_v = bool(flip_v)
            self.vcam.update_transform(flip_v=self.flip_v)

        if zoom is not None:
            self.zoom = max(1.0, min(4.0, float(zoom)))
            self._sync_vcam_zoom()
            phone_cmd_data["zoom"] = self.zoom

        if torch is not None:
            self.torch = bool(torch)
            phone_cmd_data["torch"] = self.torch

        if preview_enabled is not None:
            self.webrtc.preview_enabled = bool(preview_enabled)

        if audio_enabled is not None:
            self.audio.configure(enabled=bool(audio_enabled))
            phone_cmd_data["audio_enabled"] = self.audio.enabled

        if reconfig_needed:
            w, h = RESOLUTION_PRESETS[self.resolution]
            try:
                await asyncio.to_thread(
                    self.vcam.reconfigure,
                    width=w,
                    height=h,
                    fps=self.fps,
                    fit_mode=self.fit_mode,
                )
            except Exception as exc:
                logger.error("Gagal mengubah resolusi virtual camera: %s", exc)

        if notify_phone and phone_cmd_data:
            await self._send_phone_command("apply_settings", phone_cmd_data)

        await self.broadcast_state()

    # ------------------------------------------------------------------
    # HTTP & WebSocket handlers (Dashboard)
    # ------------------------------------------------------------------

    async def _handle_dashboard_index(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(self.config.web_dir / "dashboard" / "index.html")

    async def _handle_api_state(self, request: web.Request) -> web.Response:
        return web.json_response(self.build_state_payload())

    async def _handle_api_qr(self, request: web.Request) -> web.Response:
        ip = request.query.get("ip") or self.selected_ip
        valid_ips = {iface.ip for iface in self.interfaces}
        if ip not in valid_ips:
            ip = self.selected_ip
        svg = render_qr_svg(self.phone_url(ip))
        return web.Response(text=svg, content_type="image/svg+xml")

    async def _handle_api_select_ip(self, request: web.Request) -> web.Response:
        body = await request.json()
        ip = body.get("ip")
        if any(iface.ip == ip for iface in self.interfaces):
            self.selected_ip = ip
            await self.broadcast_state()
            return web.json_response({"ok": True, "phone_url": self.phone_url()})
        return web.json_response({"ok": False, "error": "IP tidak valid"}, status=400)

    async def _handle_api_refresh_network(self, request: web.Request) -> web.Response:
        self.interfaces = list_lan_interfaces()
        if not any(iface.ip == self.selected_ip for iface in self.interfaces):
            self.selected_ip = self.interfaces[0].ip
        await self.broadcast_state()
        return web.json_response(self.build_state_payload())

    async def _handle_api_settings(self, request: web.Request) -> web.Response:
        body = await request.json()
        await self.apply_settings(
            resolution=body.get("resolution"),
            fps=body.get("fps"),
            fit_mode=body.get("fit_mode"),
            facing_mode=body.get("facing_mode"),
            rotation=body.get("rotation"),
            flip_h=body.get("flip_h"),
            flip_v=body.get("flip_v"),
            zoom=body.get("zoom"),
            torch=body.get("torch"),
            preview_enabled=body.get("preview_enabled"),
            audio_enabled=body.get("audio_enabled"),
            notify_phone=True,
        )
        return web.json_response(self.build_state_payload())

    async def _handle_api_switch_camera(self, request: web.Request) -> web.Response:
        next_facing = "user" if self.facing_mode == "environment" else "environment"
        self.facing_mode = next_facing
        if next_facing == "user":
            self.torch = False
        await self._send_phone_command("switch_camera", {"facing_mode": next_facing})
        await self.broadcast_state()
        return web.json_response({"ok": True, "facing_mode": next_facing})

    async def _handle_api_audio(self, request: web.Request) -> web.Response:
        body = await request.json()
        prev_enabled = self.audio.enabled
        self.audio.configure(
            enabled=body.get("enabled"),
            device_id=body.get("device_id"),
            gain=body.get("gain"),
            muted=body.get("muted"),
        )
        if self.audio.enabled != prev_enabled:
            await self._send_phone_command(
                "apply_settings",
                {"audio_enabled": self.audio.enabled},
            )
        await self.broadcast_state()
        return web.json_response(self.build_state_payload())

    async def _handle_api_usb_status(self, request: web.Request) -> web.Response:
        status = await asyncio.to_thread(self.usb.status_dict)
        return web.json_response(status)

    async def _handle_api_usb_connect(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            body = {}
        serial = body.get("serial")
        launch_browser = bool(body.get("launch_browser", True))
        ok, message = await asyncio.to_thread(
            self.usb.connect,
            serial=serial,
            launch_browser=launch_browser,
        )
        await self.broadcast_state()
        return web.json_response({"ok": ok, "message": message, "usb": self.usb.status_dict()})

    async def _handle_api_usb_disconnect(self, request: web.Request) -> web.Response:
        await self._send_phone_command("disconnect")
        await asyncio.to_thread(self.usb.disconnect)
        await self.webrtc.end_usb_session()
        await self.broadcast_state()
        return web.json_response({"ok": True, "usb": self.usb.status_dict()})

    async def _handle_api_vcam_retry(self, request: web.Request) -> web.Response:
        try:
            await asyncio.to_thread(self.vcam.open)
        except Exception:
            pass
        await self.broadcast_state()
        return web.json_response(self.build_state_payload())

    async def _handle_api_vcam_select(self, request: web.Request) -> web.Response:
        body = await request.json()
        backend = body.get("backend")
        device = body.get("device")
        try:
            await asyncio.to_thread(self.vcam.select_backend, backend, device)
        except Exception:
            pass
        await self.broadcast_state()
        return web.json_response(self.build_state_payload())

    async def _handle_api_disconnect_phone(self, request: web.Request) -> web.Response:
        await self._send_phone_command("disconnect")
        await self.webrtc.close_active()
        return web.json_response({"ok": True})

    async def _handle_preview_mjpeg(self, request: web.Request) -> web.StreamResponse:
        """Serve optional MJPEG preview stream for the laptop dashboard."""
        response = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "multipart/x-mixed-replace; boundary=frame",
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "Pragma": "no-cache",
            },
        )
        await response.prepare(request)
        try:
            while True:
                jpeg = await self.webrtc.wait_next_preview(timeout=1.5)
                if jpeg is None:
                    continue
                chunk = (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(jpeg)}\r\n\r\n".encode("ascii")
                    + jpeg
                    + b"\r\n"
                )
                await response.write(chunk)
        except (asyncio.CancelledError, ConnectionError, OSError):
            pass
        except Exception:
            logger.debug("MJPEG preview stream berakhir", exc_info=True)
        return response

    async def _handle_ws_dashboard(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20.0)
        await ws.prepare(request)
        self._dashboard_sockets.add(ws)
        try:
            await ws.send_str(json.dumps(self.build_state_payload()))
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        continue
                    if data.get("type") == "apply_settings":
                        await self.apply_settings(
                            resolution=data.get("resolution"),
                            fps=data.get("fps"),
                            fit_mode=data.get("fit_mode"),
                            facing_mode=data.get("facing_mode"),
                            rotation=data.get("rotation"),
                            flip_h=data.get("flip_h"),
                            flip_v=data.get("flip_v"),
                            zoom=data.get("zoom"),
                            torch=data.get("torch"),
                            preview_enabled=data.get("preview_enabled"),
                            audio_enabled=data.get("audio_enabled"),
                            notify_phone=True,
                        )
        finally:
            self._dashboard_sockets.discard(ws)
        return ws

    # ------------------------------------------------------------------
    # HTTP & WebSocket handlers (Phone HTTPS + USB HTTP Servers)
    # ------------------------------------------------------------------

    async def _handle_phone_redirect(self, request: web.Request) -> web.StreamResponse:
        raise web.HTTPFound("/phone")

    async def _handle_phone_index(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(self.config.web_dir / "phone" / "index.html")

    async def _handle_webrtc_offer(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            sdp = body["sdp"]
            sdp_type = body["type"]
        except Exception:
            return web.json_response({"error": "Payload SDP tidak valid"}, status=400)

        if not self.vcam.is_open:
            try:
                await asyncio.to_thread(self.vcam.open)
            except Exception as exc:
                logger.warning("Virtual camera belum siap saat menerima offer: %s", exc)

        answer = await self.webrtc.handle_offer(sdp=sdp, sdp_type=sdp_type)
        return web.json_response(answer)

    async def _handle_ws_phone(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=15.0)
        await ws.prepare(request)
        self._phone_sockets.add(ws)
        await self.broadcast_state()
        try:
            await ws.send_str(json.dumps(self.build_state_payload()))
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue

                if data.get("type") == "phone_state":
                    caps = data.get("capabilities")
                    if isinstance(caps, dict):
                        self.phone_capabilities = {
                            "torch": bool(caps.get("torch", False)),
                            "zoom_supported": bool(caps.get("zoom_supported", False)),
                            "zoom_min": float(caps.get("zoom_min", 1.0)),
                            "zoom_max": float(caps.get("zoom_max", 4.0)),
                        }
                        self._sync_vcam_zoom()
                    await self.apply_settings(
                        resolution=data.get("resolution"),
                        fps=data.get("fps"),
                        facing_mode=data.get("facing_mode"),
                        rotation=data.get("rotation"),
                        flip_h=data.get("flip_h"),
                        flip_v=data.get("flip_v"),
                        zoom=data.get("zoom"),
                        torch=data.get("torch"),
                        audio_enabled=data.get("audio_enabled"),
                        notify_phone=False,
                    )
        finally:
            self._phone_sockets.discard(ws)
            await self.broadcast_state()
        return ws

    async def _handle_ws_usb_media(self, request: web.Request) -> web.WebSocketResponse:
        """High-speed binary WebSocket endpoint for pure USB ADB video (JPEG) + audio (PCM16)."""
        ws = web.WebSocketResponse(heartbeat=15.0, max_msg_size=8 * 1024 * 1024)
        await ws.prepare(request)

        if not self.vcam.is_open:
            try:
                await asyncio.to_thread(self.vcam.open)
            except Exception as exc:
                logger.warning("Virtual camera belum siap saat menerima stream USB: %s", exc)

        await self.webrtc.begin_usb_session()
        try:
            async for msg in ws:
                if msg.type != WSMsgType.BINARY:
                    continue
                data: bytes = msg.data
                if not data:
                    continue
                pkt_type = data[0]
                if pkt_type == USB_PKT_VIDEO_JPEG and len(data) > 1:
                    await self.webrtc.handle_usb_jpeg(data[1:])
                elif pkt_type == USB_PKT_AUDIO_PCM16 and len(data) > 5:
                    sample_rate = struct.unpack_from("<I", data, 1)[0]
                    self.webrtc.handle_usb_pcm(data[5:], sample_rate=sample_rate)
        finally:
            await self.webrtc.end_usb_session()
        return ws

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def _create_dashboard_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/", self._handle_dashboard_index)
        app.router.add_get("/dashboard", self._handle_dashboard_index)
        app.router.add_get("/api/state", self._handle_api_state)
        app.router.add_get("/api/qr.svg", self._handle_api_qr)
        app.router.add_post("/api/select-ip", self._handle_api_select_ip)
        app.router.add_post("/api/refresh-network", self._handle_api_refresh_network)
        app.router.add_post("/api/settings", self._handle_api_settings)
        app.router.add_post("/api/switch-camera", self._handle_api_switch_camera)
        app.router.add_post("/api/audio", self._handle_api_audio)
        app.router.add_get("/api/usb/status", self._handle_api_usb_status)
        app.router.add_post("/api/usb/connect", self._handle_api_usb_connect)
        app.router.add_post("/api/usb/disconnect", self._handle_api_usb_disconnect)
        app.router.add_post("/api/vcam/retry", self._handle_api_vcam_retry)
        app.router.add_post("/api/vcam/select", self._handle_api_vcam_select)
        app.router.add_post("/api/disconnect", self._handle_api_disconnect_phone)
        app.router.add_get("/api/preview.mjpeg", self._handle_preview_mjpeg)
        app.router.add_get("/ws/dashboard", self._handle_ws_dashboard)
        app.router.add_static("/static", self.config.web_dir / "dashboard", show_index=False)
        return app

    def _create_phone_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/", self._handle_phone_redirect)
        app.router.add_get("/phone", self._handle_phone_index)
        app.router.add_get("/api/state", self._handle_api_state)
        app.router.add_post("/api/offer", self._handle_webrtc_offer)
        app.router.add_get("/ws/phone", self._handle_ws_phone)
        app.router.add_get("/ws/usb-media", self._handle_ws_usb_media)
        app.router.add_static("/static", self.config.web_dir / "phone", show_index=False)
        return app

    async def start(self) -> None:
        """Open virtual camera, prepare TLS cert, and start Dashboard, Wi-Fi HTTPS, & USB HTTP servers."""
        try:
            await asyncio.to_thread(self.vcam.open)
        except Exception as exc:
            logger.warning("Server tetap berjalan tanpa virtual camera aktif: %s", exc)

        if self.audio.enabled:
            self.audio.start()

        lan_ips = [iface.ip for iface in self.interfaces]
        cert_path, key_path = ensure_self_signed_cert(self.config.cert_dir, lan_ips)
        ssl_ctx = create_ssl_context(cert_path, key_path)

        dashboard_app = self._create_dashboard_app()
        phone_app = self._create_phone_app()
        usb_phone_app = self._create_phone_app()

        self._dashboard_runner = web.AppRunner(dashboard_app, access_log=None)
        await self._dashboard_runner.setup()
        await web.TCPSite(
            self._dashboard_runner,
            host=self.config.dashboard_host,
            port=self.config.dashboard_port,
        ).start()

        self._phone_runner = web.AppRunner(phone_app, access_log=None)
        await self._phone_runner.setup()
        await web.TCPSite(
            self._phone_runner,
            host=self.config.phone_host,
            port=self.config.phone_port,
            ssl_context=ssl_ctx,
        ).start()

        # Localhost-only HTTP listener for Android USB ADB reverse (`http://localhost:8444/phone?mode=usb`)
        self._usb_runner = web.AppRunner(usb_phone_app, access_log=None)
        await self._usb_runner.setup()
        await web.TCPSite(
            self._usb_runner,
            host="127.0.0.1",
            port=self.config.usb_port,
        ).start()

        self._stats_task = asyncio.create_task(self._stats_loop(), name="stats-broadcaster")

    async def stop(self) -> None:
        """Gracefully shut down tasks, WebRTC session, USB tunnel, audio, servers, and virtual cam."""
        if self._stats_task is not None:
            self._stats_task.cancel()
            try:
                await self._stats_task
            except asyncio.CancelledError:
                pass
            self._stats_task = None

        await self.webrtc.close_active()

        for ws in list(self._dashboard_sockets | self._phone_sockets):
            if not ws.closed:
                await ws.close()
        self._dashboard_sockets.clear()
        self._phone_sockets.clear()

        for attr in ("_usb_runner", "_phone_runner", "_dashboard_runner"):
            runner: web.AppRunner | None = getattr(self, attr)
            setattr(self, attr, None)
            if runner is not None:
                await runner.cleanup()

        await asyncio.to_thread(self.usb.disconnect)
        await asyncio.to_thread(self.audio.stop)
        await asyncio.to_thread(self.vcam.close)
