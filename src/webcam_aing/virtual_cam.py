"""Virtual camera frame pipeline (transforms, zoom, USB JPEG decode, pyvirtualcam)."""

from __future__ import annotations

import io
import logging
import platform
import threading
from dataclasses import dataclass
from typing import Literal

import av
import numpy as np
import pyvirtualcam
from PIL import Image

logger = logging.getLogger(__name__)

FitMode = Literal["cover", "contain"]


@dataclass
class VideoTransform:
    """Real-time geometric video transforms applied before virtual camera output."""

    rotation: int = 0  # Clockwise degrees: 0, 90, 180, 270
    flip_h: bool = False  # Mirror left-right
    flip_v: bool = False  # Flip top-bottom
    digital_zoom: float = 1.0  # 1.0 (off) .. 4.0

    @property
    def is_identity(self) -> bool:
        return (
            self.rotation % 360 == 0
            and not self.flip_h
            and not self.flip_v
            and self.digital_zoom <= 1.01
        )


def apply_rgb_transforms(rgb: np.ndarray, transform: VideoTransform) -> np.ndarray:
    """Apply clockwise rotation, flips, and center digital zoom to an RGB24 array."""
    out = rgb

    rot = transform.rotation % 360
    if rot == 90:
        out = np.rot90(out, k=-1)
    elif rot == 180:
        out = np.rot90(out, k=2)
    elif rot == 270:
        out = np.rot90(out, k=1)

    if transform.flip_h:
        out = out[:, ::-1, :]
    if transform.flip_v:
        out = out[::-1, :, :]

    zoom = max(1.0, min(4.0, float(transform.digital_zoom)))
    if zoom > 1.01:
        h, w = out.shape[:2]
        crop_w = max(16, int(round(w / zoom)))
        crop_h = max(16, int(round(h / zoom)))
        x0 = (w - crop_w) // 2
        y0 = (h - crop_h) // 2
        out = out[y0 : y0 + crop_h, x0 : x0 + crop_w, :]

    return np.ascontiguousarray(out)


def _fit_av_frame_only(
    frame: av.VideoFrame,
    target_width: int,
    target_height: int,
    fit_mode: FitMode = "cover",
    canvas: np.ndarray | None = None,
) -> np.ndarray:
    """Scale and crop/pad an av.VideoFrame to exact RGB24 (target_height, target_width, 3)."""
    in_w = frame.width
    in_h = frame.height

    if in_w == target_width and in_h == target_height:
        return np.ascontiguousarray(frame.to_ndarray(format="rgb24"))

    if fit_mode == "contain":
        scale = min(target_width / in_w, target_height / in_h)
        scaled_w = max(2, min(target_width, int(round(in_w * scale))))
        scaled_h = max(2, min(target_height, int(round(in_h * scale))))

        resized = frame.reformat(
            width=scaled_w,
            height=scaled_h,
            format="rgb24",
        ).to_ndarray()

        if canvas is None or canvas.shape != (target_height, target_width, 3):
            out = np.zeros((target_height, target_width, 3), dtype=np.uint8)
        else:
            canvas.fill(0)
            out = canvas

        x0 = (target_width - scaled_w) // 2
        y0 = (target_height - scaled_h) // 2
        out[y0 : y0 + scaled_h, x0 : x0 + scaled_w] = resized
        return out

    # Default: "cover" (center crop so Zoom/Meet gets full-bleed 16:9 image)
    scale = max(target_width / in_w, target_height / in_h)
    scaled_w = max(target_width, int(round(in_w * scale)))
    scaled_h = max(target_height, int(round(in_h * scale)))

    resized = frame.reformat(
        width=scaled_w,
        height=scaled_h,
        format="rgb24",
    ).to_ndarray()

    x0 = (scaled_w - target_width) // 2
    y0 = (scaled_h - target_height) // 2
    cropped = resized[y0 : y0 + target_height, x0 : x0 + target_width]
    return np.ascontiguousarray(cropped)


def fit_video_frame_to_rgb(
    frame: av.VideoFrame,
    target_width: int,
    target_height: int,
    fit_mode: FitMode = "cover",
    canvas: np.ndarray | None = None,
    transform: VideoTransform | None = None,
) -> np.ndarray:
    """Apply optional transforms + aspect-ratio fit to an av.VideoFrame."""
    if transform is None or transform.is_identity:
        return _fit_av_frame_only(frame, target_width, target_height, fit_mode, canvas)

    raw_rgb = frame.to_ndarray(format="rgb24")
    transformed = apply_rgb_transforms(raw_rgb, transform)
    wrapped = av.VideoFrame.from_ndarray(transformed, format="rgb24")
    return _fit_av_frame_only(wrapped, target_width, target_height, fit_mode, canvas)


def fit_rgb_array_to_target(
    rgb: np.ndarray,
    target_width: int,
    target_height: int,
    fit_mode: FitMode = "cover",
    canvas: np.ndarray | None = None,
    transform: VideoTransform | None = None,
) -> np.ndarray:
    """Apply transforms + aspect-ratio fit to a raw RGB24 numpy array."""
    work = apply_rgb_transforms(rgb, transform) if (transform and not transform.is_identity) else np.ascontiguousarray(rgb)
    wrapped = av.VideoFrame.from_ndarray(work, format="rgb24")
    return _fit_av_frame_only(wrapped, target_width, target_height, fit_mode, canvas)


def make_standby_frame(width: int, height: int) -> np.ndarray:
    """Create a clean dark standby frame shown while waiting for the phone camera."""
    frame = np.zeros((height, width, 3), dtype=np.uint8)

    y_grad = np.linspace(15, 28, height, dtype=np.uint8)[:, None]
    frame[:, :, 0] = y_grad
    frame[:, :, 1] = np.clip(y_grad.astype(np.int16) + 4, 0, 255).astype(np.uint8)
    frame[:, :, 2] = np.clip(y_grad.astype(np.int16) + 14, 0, 255).astype(np.uint8)

    yy, xx = np.ogrid[:height, :width]
    cx, cy = width // 2, height // 2
    radius = min(width, height) // 7
    dist_sq = (xx - cx) ** 2 + (yy - cy) ** 2

    outer_ring = (dist_sq <= radius**2) & (dist_sq >= int(radius * 0.84) ** 2)
    inner_dot = dist_sq <= int(radius * 0.28) ** 2
    frame[outer_ring] = (56, 189, 248)
    frame[inner_dot] = (14, 165, 233)
    return frame


def list_registered_windows_virtual_cams() -> list[dict[str, str]]:
    """Inspect Windows DirectShow camera registry to discover supported virtual cameras."""
    if platform.system().lower() != "windows":
        return []
    found: list[dict[str, str]] = []
    try:
        import winreg

        clsid_path = r"SOFTWARE\Classes\CLSID\{860BB310-5D01-11d0-BD3B-00A0C911CE86}\Instance"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, clsid_path) as root:
            idx = 0
            while True:
                try:
                    subkey_name = winreg.EnumKey(root, idx)
                    idx += 1
                except OSError:
                    break
                try:
                    with winreg.OpenKey(root, subkey_name) as sub:
                        friendly, _ = winreg.QueryValueEx(sub, "FriendlyName")
                        friendly_str = str(friendly)
                        lower = friendly_str.lower()
                        if "obs virtual camera" in lower:
                            found.append({"backend": "obs", "device": friendly_str})
                        elif "webcam aing" in lower or "unity" in lower:
                            found.append({"backend": "unitycapture", "device": friendly_str})
                except OSError:
                    continue
    except OSError:
        pass
    # Prefer custom Webcam Aing first
    found.sort(key=lambda item: (0 if "webcam aing" in item["device"].lower() else 1, item["device"]))
    return found


class VirtualCameraManager:
    """Thread-safe manager around pyvirtualcam supporting live reconfiguration & transforms."""

    def __init__(
        self,
        width: int = 1280,
        height: int = 720,
        fps: int = 30,
        fit_mode: FitMode = "cover",
        transform: VideoTransform | None = None,
        backend: str | None = None,
        device: str | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.width = width
        self.height = height
        self.fps = fps
        self.fit_mode: FitMode = fit_mode
        self.transform: VideoTransform = transform if transform is not None else VideoTransform()
        self._preferred_backend = backend
        self._preferred_device = device

        self._cam: pyvirtualcam.Camera | None = None
        self._canvas: np.ndarray | None = None
        self.device_name: str = "Belum aktif"
        self.backend_name: str = "-"
        self.last_error: str | None = None

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._cam is not None

    def open(self) -> None:
        """Open the Windows virtual camera device (custom Webcam Aing / UnityCapture or OBS)."""
        with self._lock:
            if self._cam is not None:
                return

            self.last_error = None
            if self._preferred_backend == "none":
                self.device_name = "Mode Uji (Tanpa Driver)"
                self.backend_name = "none"
                return

            attempts: list[tuple[str | None, str | None]] = []
            if self._preferred_backend or self._preferred_device:
                attempts.append((self._preferred_backend, self._preferred_device))
            else:
                # Prefer custom "Webcam Aing" UnityCapture camera if installed, then OBS Virtual Camera
                attempts.extend(
                    [
                        ("unitycapture", "Webcam Aing"),
                        ("obs", None),
                        ("unitycapture", None),
                        (None, None),
                    ]
                )

            errors: list[str] = []
            for backend, device in attempts:
                try:
                    kwargs: dict[str, object] = {
                        "width": self.width,
                        "height": self.height,
                        "fps": self.fps,
                        "fmt": pyvirtualcam.PixelFormat.RGB,
                    }
                    if backend is not None:
                        kwargs["backend"] = backend
                    if device is not None:
                        kwargs["device"] = device

                    cam = pyvirtualcam.Camera(**kwargs)
                    self._cam = cam
                    self._canvas = np.zeros((self.height, self.width, 3), dtype=np.uint8)
                    self.device_name = cam.device
                    self.backend_name = cam.backend
                    logger.info(
                        "Virtual camera terbuka: %s (backend=%s, %dx%d@%dfps)",
                        self.device_name,
                        self.backend_name,
                        self.width,
                        self.height,
                        self.fps,
                    )
                    self.send_standby()
                    return
                except Exception as exc:
                    errors.append(f"{backend or 'auto'}: {exc}")

            joined = "; ".join(errors)
            self.last_error = (
                "Gagal membuka Virtual Camera. Pastikan OBS Virtual Camera atau driver "
                "Webcam Aing (UnityCapture) terinstall dan tidak sedang aktif di OBS Studio. "
                "Detail: " + joined
            )
            logger.error(self.last_error)
            raise RuntimeError(self.last_error)

    def close(self) -> None:
        with self._lock:
            if self._cam is not None:
                try:
                    self._cam.close()
                except Exception:
                    pass
                self._cam = None
                self._canvas = None

    def select_backend(self, backend: str | None, device: str | None = None) -> None:
        """Switch the active virtual camera driver (e.g. OBS <-> Webcam Aing UnityCapture)."""
        with self._lock:
            self.close()
            self._preferred_backend = backend
            self._preferred_device = device
            self.open()

    def update_transform(
        self,
        *,
        rotation: int | None = None,
        flip_h: bool | None = None,
        flip_v: bool | None = None,
        digital_zoom: float | None = None,
    ) -> None:
        with self._lock:
            if rotation is not None:
                self.transform.rotation = int(rotation) % 360
            if flip_h is not None:
                self.transform.flip_h = bool(flip_h)
            if flip_v is not None:
                self.transform.flip_v = bool(flip_v)
            if digital_zoom is not None:
                self.transform.digital_zoom = max(1.0, min(4.0, float(digital_zoom)))

    def reconfigure(
        self,
        width: int | None = None,
        height: int | None = None,
        fps: int | None = None,
        fit_mode: FitMode | None = None,
    ) -> None:
        """Update output dimensions, FPS, or fit mode cleanly."""
        with self._lock:
            new_w = width if width is not None else self.width
            new_h = height if height is not None else self.height
            new_fps = fps if fps is not None else self.fps
            if fit_mode is not None:
                self.fit_mode = fit_mode

            dims_changed = (new_w, new_h, new_fps) != (self.width, self.height, self.fps)
            if not dims_changed:
                return

            was_open = self._cam is not None
            self.close()
            self.width = new_w
            self.height = new_h
            self.fps = new_fps
            if was_open:
                self.open()

    def send_standby(self) -> None:
        """Send a dark standby frame so meeting apps show a clean idle screen."""
        with self._lock:
            if self._cam is None:
                return
            frame = make_standby_frame(self.width, self.height)
            self._cam.send(frame)

    def send_av_frame(self, frame: av.VideoFrame) -> np.ndarray | None:
        """Format, transform, and push an incoming WebRTC av.VideoFrame to the virtual camera."""
        with self._lock:
            rgb = fit_video_frame_to_rgb(
                frame=frame,
                target_width=self.width,
                target_height=self.height,
                fit_mode=self.fit_mode,
                canvas=self._canvas,
                transform=self.transform,
            )
            if self._cam is not None:
                self._cam.send(rgb)
            return rgb

    def send_jpeg_bytes(self, jpeg_bytes: bytes) -> tuple[np.ndarray, int, int] | None:
        """Decode JPEG bytes (from USB binary WebSocket), transform, and push to virtual camera."""
        try:
            with Image.open(io.BytesIO(jpeg_bytes)) as img:
                rgb_in = np.asarray(img.convert("RGB"), dtype=np.uint8)
        except Exception:
            logger.debug("Gagal decode frame JPEG USB", exc_info=True)
            return None

        in_h, in_w = rgb_in.shape[:2]
        with self._lock:
            rgb_out = fit_rgb_array_to_target(
                rgb=rgb_in,
                target_width=self.width,
                target_height=self.height,
                fit_mode=self.fit_mode,
                canvas=self._canvas,
                transform=self.transform,
            )
            if self._cam is not None:
                self._cam.send(rgb_out)
            return rgb_out, in_w, in_h
