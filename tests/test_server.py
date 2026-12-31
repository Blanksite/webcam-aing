"""Integration tests for HTTP/HTTPS/USB routes, QR, WebRTC video+audio, and USB binary WS."""

from __future__ import annotations

import asyncio
import fractions
import io
import ssl
import struct
from pathlib import Path

import aiohttp
import av
import numpy as np
import pytest
from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from PIL import Image

from webcam_aing.config import AppConfig
from webcam_aing.server import (
    USB_PKT_AUDIO_PCM16,
    USB_PKT_VIDEO_JPEG,
    WebcamAingServer,
    render_qr_svg,
)


class SyntheticVideoTrack(VideoStreamTrack):
    """Generates solid test RGB frames for end-to-end WebRTC testing."""

    def __init__(self, width: int = 640, height: int = 360) -> None:
        super().__init__()
        self._width = width
        self._height = height
        self._counter = 0

    async def recv(self) -> av.VideoFrame:
        pts, time_base = await self.next_timestamp()
        color = (self._counter * 7) % 255
        arr = np.full((self._height, self._width, 3), color, dtype=np.uint8)
        frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
        frame.pts = pts
        frame.time_base = time_base if time_base else fractions.Fraction(1, 90000)
        self._counter += 1
        return frame


def test_render_qr_svg() -> None:
    svg = render_qr_svg("https://192.168.1.10:8443/phone")
    assert "<svg" in svg
    assert "</svg>" in svg


@pytest.mark.asyncio
async def test_server_endpoints_webrtc_and_usb_media() -> None:
    config = AppConfig(
        dashboard_port=18080,
        phone_port=18443,
        usb_port=18444,
        open_browser=False,
        vcam_backend="none",
    )
    config.project_root = Path(__file__).resolve().parents[1]

    server = WebcamAingServer(config)
    client_pc: RTCPeerConnection | None = None
    try:
        await server.start()

        async with aiohttp.ClientSession() as session:
            # 1. Dashboard HTTP index & state
            async with session.get("http://127.0.0.1:18080/") as resp:
                assert resp.status == 200
                assert "Webcam Aing" in await resp.text()

            async with session.get("http://127.0.0.1:18080/api/state") as resp:
                assert resp.status == 200
                data = await resp.json()
                assert data["app_name"] == "Webcam Aing"
                assert "audio" in data
                assert "usb" in data

            # 2. Settings API (rotation, mirror, zoom, torch)
            async with session.post(
                "http://127.0.0.1:18080/api/settings",
                json={"rotation": 90, "flip_h": True, "zoom": 1.8},
            ) as resp:
                assert resp.status == 200
                updated = await resp.json()
                assert updated["settings"]["rotation"] == 90
                assert updated["settings"]["flip_h"] is True
                assert updated["settings"]["zoom"] == 1.8

            # Reset transforms before streaming check
            await session.post(
                "http://127.0.0.1:18080/api/settings",
                json={"rotation": 0, "flip_h": False, "zoom": 1.0},
            )

            # 3. QR SVG endpoint
            async with session.get("http://127.0.0.1:18080/api/qr.svg") as resp:
                assert resp.status == 200
                assert resp.content_type == "image/svg+xml"
                assert "<svg" in await resp.text()

            # 4. Phone HTTPS page + Full Wi-Fi WebRTC video streaming
            ssl_ctx = ssl.create_default_context()
            ssl_ctx.check_hostname = False
            ssl_ctx.verify_mode = ssl.CERT_NONE

            async with session.get("https://127.0.0.1:18443/phone", ssl=ssl_ctx) as resp:
                assert resp.status == 200
                assert "Webcam Aing" in await resp.text()

            client_pc = RTCPeerConnection()
            client_pc.addTrack(SyntheticVideoTrack())
            offer = await client_pc.createOffer()
            await client_pc.setLocalDescription(offer)

            async with session.post(
                "https://127.0.0.1:18443/api/offer",
                json={
                    "sdp": client_pc.localDescription.sdp,
                    "type": client_pc.localDescription.type,
                },
                ssl=ssl_ctx,
            ) as resp:
                assert resp.status == 200
                answer = await resp.json()
                assert answer["type"] == "answer"
                await client_pc.setRemoteDescription(
                    RTCSessionDescription(sdp=answer["sdp"], type=answer["type"])
                )

            for _ in range(50):
                if server.webrtc.stats.total_frames >= 3 and server.webrtc.latest_preview_jpeg:
                    break
                await asyncio.sleep(0.1)

            assert server.webrtc.stats.total_frames >= 3
            assert server.webrtc.stats.transport == "webrtc"
            assert server.webrtc.latest_preview_jpeg[:2] == b"\xff\xd8"

            await client_pc.close()
            client_pc = None

            # 5. Pure USB HTTP endpoint + Binary WebSocket video (JPEG) & audio (PCM16)
            async with session.get("http://127.0.0.1:18444/phone?mode=usb") as resp:
                assert resp.status == 200
                assert "Webcam Aing" in await resp.text()

            buf = io.BytesIO()
            Image.new("RGB", (640, 360), color=(40, 180, 220)).save(buf, format="JPEG")
            video_pkt = bytes([USB_PKT_VIDEO_JPEG]) + buf.getvalue()
            pcm_samples = (np.ones(480, dtype="<i2") * 5000).tobytes()
            audio_pkt = bytes([USB_PKT_AUDIO_PCM16]) + struct.pack("<I", 48000) + pcm_samples

            async with session.ws_connect("http://127.0.0.1:18444/ws/usb-media") as usb_ws:
                await usb_ws.send_bytes(video_pkt)
                await usb_ws.send_bytes(audio_pkt)
                await asyncio.sleep(0.2)
                assert server.webrtc.stats.transport == "usb"
                assert server.webrtc.stats.input_width == 640
                assert server.webrtc.stats.input_height == 360
                assert server.webrtc.stats.audio_active is True
                assert server.audio.level > 0.0
    finally:
        if client_pc is not None:
            await client_pc.close()
        await server.stop()
