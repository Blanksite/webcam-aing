"""Real-time phone microphone -> Windows audio output / virtual cable bridge."""

from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import asdict, dataclass

import av
import numpy as np
import sounddevice as sd

logger = logging.getLogger(__name__)

TARGET_SAMPLE_RATE = 48000
TARGET_CHANNELS = 1
BLOCK_SIZE = 960  # 20 ms at 48 kHz
MAX_BUFFER_SAMPLES = TARGET_SAMPLE_RATE // 4  # Max 250 ms latency cap

_VIRTUAL_AUDIO_KEYWORDS = (
    "cable input",
    "vb-audio",
    "voicemeeter",
    "virtual audio",
    "transcreen",
    "pico streaming",
)


@dataclass(frozen=True)
class AudioOutputDevice:
    """Represents a selectable Windows audio playback endpoint."""

    id: int
    name: str
    hostapi: str
    is_virtual_cable: bool = False
    is_default: bool = False

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _is_virtual_cable_name(name: str) -> bool:
    lower = name.lower()
    return any(kw in lower for kw in _VIRTUAL_AUDIO_KEYWORDS)


def list_audio_output_devices() -> list[AudioOutputDevice]:
    """List Windows playback devices, prioritizing Virtual Audio Cables and WASAPI."""
    try:
        raw_devices = sd.query_devices()
        hostapis = sd.query_hostapis()
        default_out = sd.default.device[1] if sd.default.device else -1
    except Exception as exc:
        logger.warning("Gagal membaca perangkat audio Windows: %s", exc)
        return []

    host_priority = {
        "Windows WASAPI": 0,
        "Windows DirectSound": 1,
        "MME": 2,
        "Windows WDM-KS": 3,
    }

    best_by_name: dict[str, tuple[int, AudioOutputDevice]] = {}

    for idx, dev in enumerate(raw_devices):
        if int(dev.get("max_output_channels", 0)) <= 0:
            continue
        name = str(dev.get("name", f"Output {idx}")).strip()
        hostapi_idx = int(dev.get("hostapi", 0))
        host_name = (
            str(hostapis[hostapi_idx].get("name", ""))
            if 0 <= hostapi_idx < len(hostapis)
            else ""
        )
        rank = host_priority.get(host_name, 9)
        key = name.lower()
        item = AudioOutputDevice(
            id=idx,
            name=name,
            hostapi=host_name,
            is_virtual_cable=_is_virtual_cable_name(name),
            is_default=(idx == default_out),
        )
        existing = best_by_name.get(key)
        if existing is None or rank < existing[0]:
            best_by_name[key] = (rank, item)

    devices = [entry[1] for entry in best_by_name.values()]
    devices.sort(
        key=lambda d: (
            0 if d.is_virtual_cable else 1,
            0 if d.is_default else 1,
            d.name.lower(),
        )
    )
    return devices


class AudioOutputManager:
    """Thread-safe low-latency audio sink that plays phone microphone frames to Windows."""

    def __init__(
        self,
        device_id: int | None = None,
        enabled: bool = False,
        gain: float = 1.0,
    ) -> None:
        self._lock = threading.RLock()
        self._buf_lock = threading.Lock()
        self._chunks: deque[np.ndarray] = deque()
        self._buffered_samples: int = 0

        self.enabled: bool = enabled
        self.gain: float = max(0.0, min(2.0, float(gain)))
        self.muted: bool = False
        self.device_id: int | None = device_id
        self.device_name: str = "Belum dipilih"
        self.last_error: str | None = None
        self.level: float = 0.0  # Live VU meter (0.0 .. 1.0)

        self._stream: sd.OutputStream | None = None
        self._resampler = av.AudioResampler(
            format="fltp",
            layout="mono",
            rate=TARGET_SAMPLE_RATE,
        )

        # Auto-pick best default device (Virtual Cable first, else system default)
        if self.device_id is None:
            devices = list_audio_output_devices()
            if devices:
                self.device_id = devices[0].id
                self.device_name = devices[0].name

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._stream is not None and self._stream.active

    def _audio_callback(
        self,
        outdata: np.ndarray,
        frames: int,
        time_info: object,
        status: sd.CallbackFlags,
    ) -> None:
        needed = frames
        out = np.zeros(needed, dtype=np.float32)
        filled = 0

        with self._buf_lock:
            while filled < needed and self._chunks:
                chunk = self._chunks[0]
                take = min(needed - filled, len(chunk))
                out[filled : filled + take] = chunk[:take]
                filled += take
                if take == len(chunk):
                    self._chunks.popleft()
                else:
                    self._chunks[0] = chunk[take:]
                self._buffered_samples = max(0, self._buffered_samples - take)

        if self.muted or not self.enabled:
            out.fill(0.0)
        elif self.gain != 1.0:
            np.multiply(out, self.gain, out=out)
            np.clip(out, -1.0, 1.0, out=out)

        outdata[:, 0] = out

    def start(self) -> None:
        """Open the selected sounddevice OutputStream if enabled."""
        with self._lock:
            if not self.enabled:
                return
            if self._stream is not None:
                return
            self.last_error = None
            try:
                devices = list_audio_output_devices()
                if self.device_id is not None:
                    matched = next((d for d in devices if d.id == self.device_id), None)
                    if matched:
                        self.device_name = matched.name
                elif devices:
                    self.device_id = devices[0].id
                    self.device_name = devices[0].name

                self._stream = sd.OutputStream(
                    samplerate=TARGET_SAMPLE_RATE,
                    blocksize=BLOCK_SIZE,
                    device=self.device_id,
                    channels=TARGET_CHANNELS,
                    dtype="float32",
                    latency="low",
                    callback=self._audio_callback,
                )
                self._stream.start()
                logger.info("Audio output aktif: %s (id=%s)", self.device_name, self.device_id)
            except Exception as exc:
                self.last_error = f"Gagal membuka output audio ({self.device_name}): {exc}"
                logger.warning(self.last_error)
                self._stream = None

    def stop(self) -> None:
        """Stop the sounddevice OutputStream and clear buffered audio."""
        with self._lock:
            if self._stream is not None:
                try:
                    self._stream.stop()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
            self.clear_buffer()
            self.level = 0.0

    def clear_buffer(self) -> None:
        with self._buf_lock:
            self._chunks.clear()
            self._buffered_samples = 0

    def configure(
        self,
        *,
        enabled: bool | None = None,
        device_id: int | None = None,
        gain: float | None = None,
        muted: bool | None = None,
    ) -> None:
        with self._lock:
            restart_needed = False
            if enabled is not None and bool(enabled) != self.enabled:
                self.enabled = bool(enabled)
                restart_needed = True

            if device_id is not None and int(device_id) != self.device_id:
                self.device_id = int(device_id)
                devices = list_audio_output_devices()
                matched = next((d for d in devices if d.id == self.device_id), None)
                self.device_name = matched.name if matched else f"Device #{self.device_id}"
                restart_needed = True

            if gain is not None:
                self.gain = max(0.0, min(2.0, float(gain)))

            if muted is not None:
                self.muted = bool(muted)

            if restart_needed:
                self.stop()
                if self.enabled:
                    self.start()

    def _enqueue_samples(self, samples: np.ndarray) -> None:
        if samples.size == 0:
            return
        flat = np.ascontiguousarray(samples.reshape(-1), dtype=np.float32)

        # Smooth RMS level indicator for Dashboard VU meter
        rms = float(np.sqrt(np.mean(flat * flat)))
        scaled_level = min(1.0, rms * 3.5 * (0.0 if self.muted else self.gain))
        self.level = round(max(scaled_level, self.level * 0.65), 3)

        if not self.enabled:
            return

        if self._stream is None:
            self.start()

        with self._buf_lock:
            self._chunks.append(flat)
            self._buffered_samples += flat.size
            # Cap latency at ~250 ms by dropping oldest samples on jitter spikes
            while self._buffered_samples > MAX_BUFFER_SAMPLES and len(self._chunks) > 1:
                dropped = self._chunks.popleft()
                self._buffered_samples = max(0, self._buffered_samples - dropped.size)

    def push_av_frame(self, frame: av.AudioFrame) -> None:
        """Resample and enqueue an incoming WebRTC av.AudioFrame."""
        try:
            resampled_frames = self._resampler.resample(frame)
            for rf in resampled_frames:
                arr = rf.to_ndarray()
                self._enqueue_samples(arr)
        except Exception:
            logger.debug("Gagal memproses audio frame WebRTC", exc_info=True)

    def push_pcm16_bytes(self, pcm_bytes: bytes, sample_rate: int = TARGET_SAMPLE_RATE) -> None:
        """Decode Int16 little-endian mono PCM chunks (from USB WebSocket) and enqueue."""
        if not pcm_bytes or len(pcm_bytes) < 2:
            return
        usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
        samples = np.frombuffer(pcm_bytes[:usable], dtype="<i2").astype(np.float32) / 32768.0
        if sample_rate > 0 and sample_rate != TARGET_SAMPLE_RATE and samples.size > 1:
            target_len = max(1, int(round(samples.size * TARGET_SAMPLE_RATE / sample_rate)))
            x_old = np.linspace(0.0, 1.0, samples.size, dtype=np.float32)
            x_new = np.linspace(0.0, 1.0, target_len, dtype=np.float32)
            samples = np.interp(x_new, x_old, samples).astype(np.float32)
        self._enqueue_samples(samples)

    def status_dict(self) -> dict[str, object]:
        devices = list_audio_output_devices()
        has_virtual_cable = any(d.is_virtual_cable for d in devices)
        return {
            "enabled": self.enabled,
            "running": self.is_running,
            "muted": self.muted,
            "gain": self.gain,
            "device_id": self.device_id,
            "device_name": self.device_name,
            "level": self.level if self.enabled else 0.0,
            "has_virtual_cable": has_virtual_cable,
            "error": self.last_error,
            "devices": [d.to_dict() for d in devices],
        }
