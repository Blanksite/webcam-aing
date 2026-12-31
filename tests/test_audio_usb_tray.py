"""Tests for audio output manager, USB ADB parsing, and system tray icon generation."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from webcam_aing.audio_out import AudioOutputManager, list_audio_output_devices
from webcam_aing.tray import create_tray_icon_image, save_app_ico
from webcam_aing.usb_adb import find_adb_executable, parse_adb_devices_output
from webcam_aing.virtual_cam import VideoTransform, apply_rgb_transforms


SAMPLE_ADB_OUTPUT = """
List of devices attached
R5CW123456A            device product:q5qxx model:SM_F946B device:q5q transport_id:2
emulator-5554          unauthorized transport_id:3
"""


def test_parse_adb_devices_output() -> None:
    devices = parse_adb_devices_output(SAMPLE_ADB_OUTPUT)
    assert len(devices) == 2
    assert devices[0].serial == "R5CW123456A"
    assert devices[0].state == "device"
    assert devices[0].model == "SM F946B"
    assert devices[1].state == "unauthorized"


def test_find_adb_executable_returns_path_or_none() -> None:
    path = find_adb_executable()
    if path is not None:
        assert path.is_file()


def test_video_transforms_rotate_flip_zoom() -> None:
    # Build asymmetric RGB image to verify exact flip & rotation orientation
    img = np.zeros((100, 200, 3), dtype=np.uint8)
    img[0:20, 0:20] = (255, 0, 0)  # Top-left red corner

    # 90 deg clockwise turns (100, 200) -> (200, 100) and moves top-left -> top-right
    rot90 = apply_rgb_transforms(img, VideoTransform(rotation=90))
    assert rot90.shape == (200, 100, 3)
    assert tuple(rot90[5, 95]) == (255, 0, 0)

    # Horizontal flip moves top-left -> top-right
    flipped_h = apply_rgb_transforms(img, VideoTransform(flip_h=True))
    assert flipped_h.shape == (100, 200, 3)
    assert tuple(flipped_h[5, 195]) == (255, 0, 0)

    # Vertical flip moves top-left -> bottom-left
    flipped_v = apply_rgb_transforms(img, VideoTransform(flip_v=True))
    assert tuple(flipped_v[95, 5]) == (255, 0, 0)

    # 2x digital zoom crops center to half dimensions
    zoomed = apply_rgb_transforms(img, VideoTransform(digital_zoom=2.0))
    assert zoomed.shape == (50, 100, 3)


def test_audio_output_pcm_and_level_meter() -> None:
    devices = list_audio_output_devices()
    assert isinstance(devices, list)

    audio = AudioOutputManager(enabled=False, gain=1.0)
    # Feed a 48kHz sine-like PCM16 signal; disabled audio still computes level safely without opening hardware
    tone = (np.sin(np.linspace(0, 20 * np.pi, 960)) * 16000).astype("<i2").tobytes()
    audio.push_pcm16_bytes(tone, sample_rate=48000)
    assert audio.level > 0.1
    # Test resampling from 44.1kHz -> 48kHz
    audio.push_pcm16_bytes(tone, sample_rate=44100)
    audio.stop()
    assert audio.level == 0.0


def test_tray_icon_and_ico_export(tmp_path: Path) -> None:
    img_standby = create_tray_icon_image(64, live=False)
    img_live = create_tray_icon_image(64, live=True)
    assert img_standby.size == (64, 64)
    assert img_live.size == (64, 64)

    ico_path = save_app_ico(tmp_path / "webcam-aing.ico")
    assert ico_path.is_file()
    assert ico_path.stat().st_size > 1000
