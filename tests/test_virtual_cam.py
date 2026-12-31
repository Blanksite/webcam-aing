"""Tests for virtual camera frame formatting and JPEG preview encoding."""

from __future__ import annotations

import av
import numpy as np

from webcam_aing.virtual_cam import fit_video_frame_to_rgb, make_standby_frame
from webcam_aing.webrtc_handler import encode_preview_jpeg


def _make_av_frame(width: int, height: int, color: tuple[int, int, int]) -> av.VideoFrame:
    arr = np.zeros((height, width, 3), dtype=np.uint8)
    arr[:, :] = color
    return av.VideoFrame.from_ndarray(arr, format="rgb24")


def test_fit_exact_resolution() -> None:
    frame = _make_av_frame(1280, 720, (10, 120, 240))
    rgb = fit_video_frame_to_rgb(frame, 1280, 720, fit_mode="cover")
    assert rgb.shape == (720, 1280, 3)
    assert rgb.flags["C_CONTIGUOUS"]
    assert tuple(rgb[360, 640]) == (10, 120, 240)


def test_fit_portrait_to_landscape_cover() -> None:
    # Phone held in portrait (720x1280) sent to 1280x720 virtual cam
    frame = _make_av_frame(720, 1280, (50, 200, 90))
    rgb = fit_video_frame_to_rgb(frame, 1280, 720, fit_mode="cover")
    assert rgb.shape == (720, 1280, 3)
    assert rgb.flags["C_CONTIGUOUS"]
    # No black pillarbox bars in cover mode
    assert rgb[360, 5, 1] > 150
    assert rgb[360, 1274, 1] > 150


def test_fit_portrait_to_landscape_contain() -> None:
    frame = _make_av_frame(720, 1280, (200, 80, 40))
    canvas = np.zeros((720, 1280, 3), dtype=np.uint8)
    rgb = fit_video_frame_to_rgb(frame, 1280, 720, fit_mode="contain", canvas=canvas)
    assert rgb.shape == (720, 1280, 3)
    # Center has image color; far left/right edges are black pillarbox bars
    assert rgb[360, 640, 0] > 150
    assert tuple(rgb[360, 5]) == (0, 0, 0)
    assert tuple(rgb[360, 1274]) == (0, 0, 0)


def test_standby_frame_shape() -> None:
    standby = make_standby_frame(1280, 720)
    assert standby.shape == (720, 1280, 3)
    assert standby.dtype == np.uint8


def test_encode_preview_jpeg() -> None:
    frame = _make_av_frame(1280, 720, (30, 160, 220))
    jpeg = encode_preview_jpeg(frame, max_width=480)
    assert jpeg is not None
    # Valid JPEG magic header (FFD8) and end marker (FFD9)
    assert jpeg[:2] == b"\xff\xd8"
    assert jpeg[-2:] == b"\xff\xd9"
