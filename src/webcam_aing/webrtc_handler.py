"""WebRTC & USB media receiver bridging phone video/audio to Windows virtual cam & audio."""

from __future__ import annotations

import asyncio
import io
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Awaitable, Callable

import av
import numpy as np
from aiortc import MediaStreamTrack, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import MediaStreamError
from PIL import Image

from webcam_aing.audio_out import AudioOutputManager
from webcam_aing.virtual_cam import VirtualCameraManager

logger = logging.getLogger(__name__)


def encode_preview_jpeg(frame: av.VideoFrame, max_width: int = 480) -> bytes | None:
    """Encode an av.VideoFrame into a lightweight JPEG thumbnail via PyAV/FFmpeg."""
    try:
        in_w = frame.width
        in_h = frame.height
        if in_w <= 0 or in_h <= 0:
            return None

        if in_w > max_width:
            scale = max_width / in_w
            out_w = max(2, int(round(in_w * scale)) // 2 * 2)
            out_h = max(2, int(round(in_h * scale)) // 2 * 2)
        else:
            out_w = max(2, in_w // 2 * 2)
            out_h = max(2, in_h // 2 * 2)

        yuv_frame = frame.reformat(width=out_w, height=out_h, format="yuvj420p")
        yuv_frame.pts = 0

        codec = av.CodecContext.create("mjpeg", "w")
        codec.width = out_w
        codec.height = out_h
        codec.pix_fmt = "yuvj420p"
        codec.qscale = True
        codec.global_quality = 7 * av.FF_QP2LAMBDA if hasattr(av, "FF_QP2LAMBDA") else 7 * 118
        codec.open()

        packets = codec.encode(yuv_frame)
        packets.extend(codec.encode(None))
        if not packets:
            return None
        return bytes(packets[0])
    except Exception:
        logger.debug("Gagal encode preview JPEG", exc_info=True)
        return None


def encode_preview_jpeg_from_rgb(rgb: np.ndarray, max_width: int = 480) -> bytes | None:
    """Encode an already-transformed RGB24 numpy array into a lightweight preview JPEG."""
    try:
        h, w = rgb.shape[:2]
        if w <= 0 or h <= 0:
            return None
        img = Image.fromarray(rgb, mode="RGB")
        if w > max_width:
            scale = max_width / w
            out_w = max(2, int(round(w * scale)))
            out_h = max(2, int(round(h * scale)))
            img = img.resize((out_w, out_h), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=72)
        return buf.getvalue()
    except Exception:
        logger.debug("Gagal encode preview JPEG dari RGB", exc_info=True)
        return None


@dataclass
class StreamStats:
    """Live telemetry about the incoming phone video/audio stream."""

    connection_state: str = "waiting"
    transport: str = "none"  # "none", "webrtc", "usb"
    input_width: int = 0
    input_height: int = 0
    actual_fps: float = 0.0
    total_frames: int = 0
    audio_active: bool = False
    last_frame_at: float = 0.0
    _timestamps: deque[float] = field(default_factory=lambda: deque(maxlen=90))

    def record_frame(self, width: int, height: int, transport: str = "webrtc") -> None:
        now = time.monotonic()
        self._timestamps.append(now)
        self.input_width = width
        self.input_height = height
        self.transport = transport
        self.total_frames += 1
        self.last_frame_at = now
        self._recompute_fps(now)

    def _recompute_fps(self, now: float | None = None) -> None:
        now = now if now is not None else time.monotonic()
        while self._timestamps and (now - self._timestamps[0]) > 1.5:
            self._timestamps.popleft()
        if len(self._timestamps) >= 2:
            span = self._timestamps[-1] - self._timestamps[0]
            self.actual_fps = round((len(self._timestamps) - 1) / span, 1) if span > 0 else 0.0
        else:
            self.actual_fps = 0.0

    def snapshot(self) -> dict[str, object]:
        now = time.monotonic()
        if self.last_frame_at and (now - self.last_frame_at) > 2.0:
            self.actual_fps = 0.0
        else:
            self._recompute_fps(now)
        return {
            "connection_state": self.connection_state,
            "transport": self.transport,
            "input_width": self.input_width,
            "input_height": self.input_height,
            "actual_fps": self.actual_fps,
            "total_frames": self.total_frames,
            "audio_active": self.audio_active,
        }

    def reset(self) -> None:
        self.connection_state = "waiting"
        self.transport = "none"
        self.input_width = 0
        self.input_height = 0
        self.actual_fps = 0.0
        self.audio_active = False
        self.last_frame_at = 0.0
        self._timestamps.clear()


class WebRTCReceiver:
    """Manages active WebRTC (Wi-Fi) or direct USB media streams."""

    def __init__(
        self,
        vcam: VirtualCameraManager,
        audio_out: AudioOutputManager | None = None,
        on_state_change: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._vcam = vcam
        self._audio_out = audio_out
        self._on_state_change = on_state_change
        self._pc: RTCPeerConnection | None = None
        self._video_task: asyncio.Task[None] | None = None
        self._audio_task: asyncio.Task[None] | None = None
        self._session_lock = asyncio.Lock()

        self.stats = StreamStats()
        self.preview_enabled: bool = True
        self._latest_preview_jpeg: bytes | None = None
        self._preview_event = asyncio.Event()
        self._last_preview_at: float = 0.0

    @property
    def latest_preview_jpeg(self) -> bytes | None:
        return self._latest_preview_jpeg

    async def wait_next_preview(self, timeout: float = 1.0) -> bytes | None:
        try:
            await asyncio.wait_for(self._preview_event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            return None
        return self._latest_preview_jpeg

    def _publish_preview(self, jpeg: bytes | None) -> None:
        if jpeg:
            self._latest_preview_jpeg = jpeg
            self._preview_event.set()
            self._preview_event.clear()

    async def _notify_state(self) -> None:
        if self._on_state_change is not None:
            try:
                await self._on_state_change()
            except Exception:
                logger.debug("Gagal mengirim notifikasi state", exc_info=True)

    async def handle_offer(self, sdp: str, sdp_type: str) -> dict[str, str]:
        """Accept a WebRTC SDP offer from the phone browser and return an SDP answer."""
        async with self._session_lock:
            await self._close_active_unlocked()

            pc = RTCPeerConnection()
            self._pc = pc
            self.stats.reset()
            self.stats.connection_state = "connecting"
            self.stats.transport = "webrtc"
            await self._notify_state()

            @pc.on("connectionstatechange")
            async def on_connectionstatechange() -> None:
                if self._pc is not pc:
                    return
                state = pc.connectionState
                logger.info("WebRTC connection state: %s", state)
                if state == "connected":
                    self.stats.connection_state = "connected"
                elif state in ("connecting", "new"):
                    self.stats.connection_state = "connecting"
                elif state in ("failed", "closed", "disconnected"):
                    self.stats.connection_state = "waiting"
                    self.stats.actual_fps = 0.0
                    self.stats.audio_active = False
                    self._latest_preview_jpeg = None
                    if self._audio_out:
                        self._audio_out.clear_buffer()
                    await asyncio.to_thread(self._vcam.send_standby)
                    if state == "failed":
                        await self.close_active()
                await self._notify_state()

            @pc.on("track")
            def on_track(track: MediaStreamTrack) -> None:
                if self._pc is not pc:
                    return
                logger.info("Menerima WebRTC track: kind=%s", track.kind)
                if track.kind == "video":
                    if self._video_task is not None and not self._video_task.done():
                        self._video_task.cancel()
                    self._video_task = asyncio.create_task(
                        self._consume_video_track(pc, track),
                        name="webrtc-video-consumer",
                    )
                elif track.kind == "audio":
                    if self._audio_task is not None and not self._audio_task.done():
                        self._audio_task.cancel()
                    self._audio_task = asyncio.create_task(
                        self._consume_audio_track(pc, track),
                        name="webrtc-audio-consumer",
                    )

            offer = RTCSessionDescription(sdp=sdp, type=sdp_type)
            await pc.setRemoteDescription(offer)
            answer = await pc.createAnswer()
            await pc.setLocalDescription(answer)

            return {
                "sdp": pc.localDescription.sdp,
                "type": pc.localDescription.type,
            }

    async def _consume_video_track(
        self,
        pc: RTCPeerConnection,
        track: MediaStreamTrack,
    ) -> None:
        logger.info("Mulai memproses stream video WebRTC ke virtual camera...")
        try:
            while self._pc is pc:
                frame = await track.recv()
                if not isinstance(frame, av.VideoFrame):
                    continue

                self.stats.record_frame(frame.width, frame.height, transport="webrtc")
                if self.stats.connection_state != "connected":
                    self.stats.connection_state = "connected"
                    await self._notify_state()

                rgb_out = await asyncio.to_thread(self._vcam.send_av_frame, frame)

                if self.preview_enabled and rgb_out is not None:
                    now = time.monotonic()
                    if (now - self._last_preview_at) >= 0.08:
                        self._last_preview_at = now
                        jpeg = await asyncio.to_thread(encode_preview_jpeg_from_rgb, rgb_out)
                        self._publish_preview(jpeg)
        except MediaStreamError:
            logger.info("Video track dari HP berhenti.")
        except asyncio.CancelledError:
            logger.debug("Video consumer task dibatalkan.")
        except Exception:
            logger.exception("Error saat memproses frame video WebRTC")
        finally:
            if self._pc is pc:
                self.stats.actual_fps = 0.0
                self._latest_preview_jpeg = None
                await asyncio.to_thread(self._vcam.send_standby)
                await self._notify_state()

    async def _consume_audio_track(
        self,
        pc: RTCPeerConnection,
        track: MediaStreamTrack,
    ) -> None:
        logger.info("Mulai memproses stream audio mikrofon HP...")
        self.stats.audio_active = True
        await self._notify_state()
        try:
            while self._pc is pc:
                frame = await track.recv()
                if not isinstance(frame, av.AudioFrame):
                    continue
                if self._audio_out is not None:
                    self._audio_out.push_av_frame(frame)
        except MediaStreamError:
            logger.info("Audio track dari HP berhenti.")
        except asyncio.CancelledError:
            logger.debug("Audio consumer task dibatalkan.")
        except Exception:
            logger.exception("Error saat memproses audio track WebRTC")
        finally:
            if self._pc is pc:
                self.stats.audio_active = False
                if self._audio_out is not None:
                    self._audio_out.clear_buffer()
                await self._notify_state()

    # ------------------------------------------------------------------
    # Direct USB ADB Binary WebSocket Media Pipeline
    # ------------------------------------------------------------------

    async def begin_usb_session(self) -> None:
        """Close any previous WebRTC session and prepare telemetry for a USB stream."""
        async with self._session_lock:
            await self._close_active_unlocked()
            self.stats.connection_state = "connected"
            self.stats.transport = "usb"
        await self._notify_state()

    async def handle_usb_jpeg(self, jpeg_bytes: bytes) -> None:
        """Decode and push a single JPEG video frame received over USB ADB."""
        result = await asyncio.to_thread(self._vcam.send_jpeg_bytes, jpeg_bytes)
        if result is None:
            return
        rgb_out, in_w, in_h = result
        self.stats.record_frame(in_w, in_h, transport="usb")
        if self.stats.connection_state != "connected":
            self.stats.connection_state = "connected"
            await self._notify_state()

        if self.preview_enabled:
            now = time.monotonic()
            if (now - self._last_preview_at) >= 0.08:
                self._last_preview_at = now
                jpeg = await asyncio.to_thread(encode_preview_jpeg_from_rgb, rgb_out)
                self._publish_preview(jpeg)

    def handle_usb_pcm(self, pcm_bytes: bytes, sample_rate: int = 48000) -> None:
        """Push a mono Int16 PCM audio chunk received over USB ADB."""
        self.stats.audio_active = True
        if self._audio_out is not None:
            self._audio_out.push_pcm16_bytes(pcm_bytes, sample_rate=sample_rate)

    async def end_usb_session(self) -> None:
        """Clean up state when the USB media WebSocket disconnects."""
        if self.stats.transport == "usb":
            self.stats.reset()
            self._latest_preview_jpeg = None
            if self._audio_out is not None:
                self._audio_out.clear_buffer()
            await asyncio.to_thread(self._vcam.send_standby)
            await self._notify_state()

    async def _close_active_unlocked(self) -> None:
        for attr in ("_video_task", "_audio_task"):
            task: asyncio.Task[None] | None = getattr(self, attr)
            setattr(self, attr, None)
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        pc = self._pc
        self._pc = None
        if pc is not None:
            try:
                await pc.close()
            except Exception:
                logger.debug("Error saat menutup RTCPeerConnection", exc_info=True)

        if self._audio_out is not None:
            self._audio_out.clear_buffer()
        self._latest_preview_jpeg = None
        self.stats.reset()

    async def close_active(self) -> None:
        """Close the current phone session and restore the standby image."""
        async with self._session_lock:
            await self._close_active_unlocked()
        await asyncio.to_thread(self._vcam.send_standby)
        await self._notify_state()
