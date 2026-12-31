(() => {
  const els = {
    vcamBadge: document.getElementById("vcamBadge"),
    vcamBadgeText: document.getElementById("vcamBadgeText"),
    streamBadge: document.getElementById("streamBadge"),
    streamBadgeText: document.getElementById("streamBadgeText"),
    vcamAlert: document.getElementById("vcamAlert"),
    vcamAlertText: document.getElementById("vcamAlertText"),
    btnRetryVcam: document.getElementById("btnRetryVcam"),
    togglePreview: document.getElementById("togglePreview"),
    previewImg: document.getElementById("previewImg"),
    previewOverlay: document.getElementById("previewOverlay"),
    placeholderTitle: document.getElementById("placeholderTitle"),
    placeholderDesc: document.getElementById("placeholderDesc"),
    hudTransport: document.getElementById("hudTransport"),
    hudRes: document.getElementById("hudRes"),
    hudFps: document.getElementById("hudFps"),
    hudCam: document.getElementById("hudCam"),
    statOutput: document.getElementById("statOutput"),
    statInput: document.getElementById("statInput"),
    statFps: document.getElementById("statFps"),
    btnDisconnect: document.getElementById("btnDisconnect"),
    btnSwitchCam: document.getElementById("btnSwitchCam"),
    btnTorch: document.getElementById("btnTorch"),
    segResolution: document.getElementById("segResolution"),
    segFps: document.getElementById("segFps"),
    segFit: document.getElementById("segFit"),
    btnFlipH: document.getElementById("btnFlipH"),
    btnFlipV: document.getElementById("btnFlipV"),
    btnRotate: document.getElementById("btnRotate"),
    rotValue: document.getElementById("rotValue"),
    btnResetTransform: document.getElementById("btnResetTransform"),
    zoomSlider: document.getElementById("zoomSlider"),
    zoomValue: document.getElementById("zoomValue"),
    zoomModeTag: document.getElementById("zoomModeTag"),
    toggleAudio: document.getElementById("toggleAudio"),
    audioDeviceSelect: document.getElementById("audioDeviceSelect"),
    audioHint: document.getElementById("audioHint"),
    audioGainSlider: document.getElementById("audioGainSlider"),
    audioGainValue: document.getElementById("audioGainValue"),
    btnAudioMute: document.getElementById("btnAudioMute"),
    vuFill: document.getElementById("vuFill"),
    tabBtnWifi: document.getElementById("tabBtnWifi"),
    tabBtnUsb: document.getElementById("tabBtnUsb"),
    panelWifi: document.getElementById("panelWifi"),
    panelUsb: document.getElementById("panelUsb"),
    qrImage: document.getElementById("qrImage"),
    phoneUrlText: document.getElementById("phoneUrlText"),
    btnCopyUrl: document.getElementById("btnCopyUrl"),
    ipSelect: document.getElementById("ipSelect"),
    btnRefreshNet: document.getElementById("btnRefreshNet"),
    usbStatusBox: document.getElementById("usbStatusBox"),
    usbDeviceList: document.getElementById("usbDeviceList"),
    btnRefreshUsb: document.getElementById("btnRefreshUsb"),
    btnUsbConnect: document.getElementById("btnUsbConnect"),
    btnUsbDisconnect: document.getElementById("btnUsbDisconnect"),
    vcamSelect: document.getElementById("vcamSelect"),
    vcamCustomTip: document.getElementById("vcamCustomTip"),
    guideVcamName: document.getElementById("guideVcamName"),
  };

  let lastState = null;
  let previewStreamActive = false;
  let currentQrIp = null;
  let zoomDragging = false;
  let gainDragging = false;
  let ws = null;

  async function postJson(url, body = {}) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return res.json();
  }

  function setActiveSegment(container, value) {
    container.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.value === String(value));
    });
  }

  function syncPreviewStream(shouldShow) {
    if (shouldShow) {
      els.previewOverlay.classList.add("hidden");
      els.previewImg.classList.remove("hidden");
      if (!previewStreamActive) {
        els.previewImg.src = `/api/preview.mjpeg?t=${Date.now()}`;
        previewStreamActive = true;
      }
    } else {
      els.previewImg.classList.add("hidden");
      els.previewOverlay.classList.remove("hidden");
      if (previewStreamActive) {
        els.previewImg.removeAttribute("src");
        previewStreamActive = false;
      }
    }
  }

  function renderUsbSection(usb) {
    if (!usb) return;
    if (!usb.adb_found) {
      els.usbStatusBox.textContent =
        "ADB tidak ditemukan di laptop. Install Android Platform Tools untuk memakai mode kabel USB.";
      els.btnUsbConnect.disabled = true;
    } else if (usb.message) {
      els.usbStatusBox.textContent = usb.message;
      els.btnUsbConnect.disabled = false;
    } else if (usb.tunnel_active) {
      els.usbStatusBox.textContent = `Tunnel USB aktif (${usb.active_serial}) → ${usb.usb_url}`;
      els.btnUsbConnect.disabled = false;
    } else if (usb.devices && usb.devices.length > 0) {
      els.usbStatusBox.textContent = `${usb.devices.length} perangkat Android terdeteksi lewat USB. Siap dihubungkan.`;
      els.btnUsbConnect.disabled = false;
    } else {
      els.usbStatusBox.textContent =
        "ADB siap. Colok kabel USB HP Android (USB Debugging aktif) lalu klik Scan USB / Hubungkan USB.";
      els.btnUsbConnect.disabled = false;
    }

    els.btnUsbDisconnect.classList.toggle("hidden", !usb.tunnel_active);

    els.usbDeviceList.innerHTML = "";
    (usb.devices || []).forEach((dev) => {
      const div = document.createElement("div");
      div.className = "usb-device-item";
      const badge =
        dev.state === "device"
          ? "Siap"
          : dev.state === "unauthorized"
          ? "Setujui di HP"
          : dev.state;
      div.innerHTML = `
        <div>
          <strong>${dev.model}</strong>
          <small>${dev.serial}</small>
        </div>
        <span class="hud-chip">${badge}</span>
      `;
      els.usbDeviceList.appendChild(div);
    });
  }

  function renderState(state) {
    lastState = state;
    const { vcam, stream, settings, phone_capabilities, audio, usb, interfaces, selected_ip, phone_url } = state;

    // Virtual camera status
    if (vcam.open) {
      els.vcamBadge.className = "pill pill-live";
      els.vcamBadgeText.textContent = `Virtual Cam: ${vcam.device_name}`;
      els.vcamAlert.classList.add("hidden");
      els.guideVcamName.textContent = vcam.device_name;
    } else {
      els.vcamBadge.className = "pill pill-error";
      els.vcamBadgeText.textContent = "Virtual Cam Belum Aktif";
      els.vcamAlert.classList.remove("hidden");
      els.vcamAlertText.textContent =
        vcam.error || "Virtual Camera belum bisa dibuka.";
    }

    // Virtual camera device selector
    const avail = vcam.available_devices || [];
    const hasCustom = avail.some((d) => d.device.toLowerCase().includes("webcam aing"));
    els.vcamCustomTip.classList.toggle("hidden", hasCustom);
    const vcamKeys = avail.map((d) => `${d.backend}:${d.device}`).join("|");
    if (els.vcamSelect.dataset.keys !== vcamKeys) {
      els.vcamSelect.dataset.keys = vcamKeys;
      els.vcamSelect.innerHTML = "";
      if (avail.length === 0) {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = vcam.device_name || "Belum ada driver terdeteksi";
        els.vcamSelect.appendChild(opt);
      } else {
        avail.forEach((d) => {
          const opt = document.createElement("option");
          opt.value = `${d.backend}::${d.device}`;
          opt.textContent = `${d.device} (${d.backend})`;
          els.vcamSelect.appendChild(opt);
        });
      }
    }
    const activeKey = `${vcam.backend}::${vcam.device_name}`;
    if (Array.from(els.vcamSelect.options).some((o) => o.value === activeKey)) {
      els.vcamSelect.value = activeKey;
    }

    // Stream connection badge
    const isConnected = stream.connection_state === "connected";
    const isConnecting = stream.connection_state === "connecting";
    const transportLabel =
      stream.transport === "usb"
        ? "Kabel USB"
        : stream.transport === "webrtc"
        ? "Wi-Fi WebRTC"
        : "Standby";

    if (isConnected) {
      els.streamBadge.className = "pill pill-live";
      els.streamBadgeText.textContent = `LIVE (${transportLabel})`;
      els.btnDisconnect.classList.remove("hidden");
    } else if (isConnecting) {
      els.streamBadge.className = "pill pill-waiting";
      els.streamBadgeText.textContent = "Menghubungkan HP...";
      els.btnDisconnect.classList.add("hidden");
    } else {
      els.streamBadge.className = "pill pill-waiting";
      els.streamBadgeText.textContent = "Menunggu HP";
      els.btnDisconnect.classList.add("hidden");
    }

    // Preview box
    els.togglePreview.checked = Boolean(settings.preview_enabled);
    if (isConnected && settings.preview_enabled) {
      syncPreviewStream(true);
    } else {
      syncPreviewStream(false);
      if (isConnected && !settings.preview_enabled) {
        els.placeholderTitle.textContent = "Stream Aktif (Preview Dimatikan)";
        els.placeholderDesc.textContent =
          "Video tetap dikirim langsung ke Virtual Camera untuk menghemat CPU.";
      } else if (isConnecting) {
        els.placeholderTitle.textContent = "Menghubungkan ke Kamera HP...";
        els.placeholderDesc.textContent = "Sedang melakukan negosiasi koneksi.";
      } else {
        els.placeholderTitle.textContent = "Menunggu Koneksi HP";
        els.placeholderDesc.textContent = "Scan QR Code atau hubungkan via kabel USB di sebelah kanan.";
      }
    }

    // HUD & stats
    const camLabel = settings.facing_mode === "user" ? "Kamera Depan" : "Kamera Belakang";
    els.hudTransport.textContent = transportLabel;
    els.hudRes.textContent = settings.resolution;
    els.hudFps.textContent = `${Number(stream.actual_fps || 0).toFixed(1)} FPS`;
    els.hudCam.textContent = camLabel;

    els.statOutput.textContent = `${settings.width} × ${settings.height} @ ${settings.fps} FPS`;
    els.statInput.textContent =
      stream.input_width && stream.input_height
        ? `${stream.input_width} × ${stream.input_height}`
        : "-";
    els.statFps.textContent = `${Number(stream.actual_fps || 0).toFixed(1)} FPS`;

    // Video settings & transforms
    setActiveSegment(els.segResolution, settings.resolution);
    setActiveSegment(els.segFps, settings.fps);
    setActiveSegment(els.segFit, settings.fit_mode);

    els.btnFlipH.classList.toggle("active", Boolean(settings.flip_h));
    els.btnFlipV.classList.toggle("active", Boolean(settings.flip_v));
    els.rotValue.textContent = `${settings.rotation || 0}°`;

    // Flash / Torch
    const torchSupported = Boolean(phone_capabilities && phone_capabilities.torch);
    els.btnTorch.classList.toggle("active", Boolean(settings.torch));
    els.btnTorch.textContent = settings.torch ? "🔦 Flash: ON" : "🔦 Flash: Off";
    els.btnTorch.disabled = settings.facing_mode === "user" || (isConnected && !torchSupported);

    // Zoom
    const hwZoom = Boolean(phone_capabilities && phone_capabilities.zoom_supported);
    els.zoomModeTag.textContent = hwZoom ? "Optik/HW HP" : "Digital";
    if (!zoomDragging) {
      const z = Number(settings.zoom || 1.0);
      els.zoomSlider.value = String(z);
      els.zoomValue.textContent = `${z.toFixed(1)}×`;
    }

    // Audio section
    if (audio) {
      els.toggleAudio.checked = Boolean(audio.enabled);
      els.btnAudioMute.textContent = audio.muted ? "Unmute" : "Mute";
      els.btnAudioMute.classList.toggle("active", Boolean(audio.muted));
      if (!gainDragging) {
        const pct = Math.round(Number(audio.gain || 1.0) * 100);
        els.audioGainSlider.value = String(pct);
        els.audioGainValue.textContent = `${pct}%`;
      }
      const vuPct = Math.min(100, Math.round(Number(audio.level || 0) * 100));
      els.vuFill.style.width = `${vuPct}%`;

      const devKey = (audio.devices || []).map((d) => d.id).join(",");
      if (els.audioDeviceSelect.dataset.keys !== devKey) {
        els.audioDeviceSelect.dataset.keys = devKey;
        els.audioDeviceSelect.innerHTML = "";
        (audio.devices || []).forEach((d) => {
          const opt = document.createElement("option");
          opt.value = String(d.id);
          const tag = d.is_virtual_cable ? " [Virtual Cable]" : d.is_default ? " [Default]" : "";
          opt.textContent = `${d.name}${tag}`;
          els.audioDeviceSelect.appendChild(opt);
        });
      }
      if (audio.device_id !== null && audio.device_id !== undefined) {
        els.audioDeviceSelect.value = String(audio.device_id);
      }

      if (audio.error) {
        els.audioHint.textContent = audio.error;
      } else if (!audio.has_virtual_cable) {
        els.audioHint.innerHTML =
          "Belum ada Virtual Audio Cable terdeteksi. Audio tetap bisa diputar ke speaker/headset untuk tes, atau install <strong>VB-Audio Virtual Cable</strong> agar muncul sebagai mic di Zoom/Meet.";
      }
    }

    // Wi-Fi QR & IP list
    els.phoneUrlText.textContent = phone_url;
    if (currentQrIp !== selected_ip) {
      currentQrIp = selected_ip;
      els.qrImage.src = `/api/qr.svg?ip=${encodeURIComponent(selected_ip)}&t=${Date.now()}`;
    }

    const prevOptions = Array.from(els.ipSelect.options).map((o) => o.value).join(",");
    const nextOptions = interfaces.map((i) => i.ip).join(",");
    if (prevOptions !== nextOptions) {
      els.ipSelect.innerHTML = "";
      interfaces.forEach((iface) => {
        const opt = document.createElement("option");
        opt.value = iface.ip;
        const suffix = iface.is_virtual ? " [Virtual]" : "";
        opt.textContent = `${iface.ip} — ${iface.name}${suffix}`;
        els.ipSelect.appendChild(opt);
      });
    }
    if (els.ipSelect.value !== selected_ip) {
      els.ipSelect.value = selected_ip;
    }

    renderUsbSection(usb);
  }

  function connectWebSocket() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}/ws/dashboard`);
    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === "state") {
          renderState(msg);
        }
      } catch (_) {}
    };
    ws.onclose = () => {
      setTimeout(connectWebSocket, 1500);
    };
  }

  // Tabs Wi-Fi / USB
  els.tabBtnWifi.addEventListener("click", () => {
    els.tabBtnWifi.classList.add("active");
    els.tabBtnUsb.classList.remove("active");
    els.panelWifi.classList.remove("hidden");
    els.panelUsb.classList.add("hidden");
  });

  els.tabBtnUsb.addEventListener("click", async () => {
    els.tabBtnUsb.classList.add("active");
    els.tabBtnWifi.classList.remove("active");
    els.panelUsb.classList.remove("hidden");
    els.panelWifi.classList.add("hidden");
    const usb = await fetch("/api/usb/status").then((r) => r.json()).catch(() => null);
    if (usb) renderUsbSection(usb);
  });

  // Video & Transform controls
  els.segResolution.addEventListener("click", (e) => {
    const btn = e.target.closest(".seg-btn");
    if (btn) postJson("/api/settings", { resolution: btn.dataset.value });
  });

  els.segFps.addEventListener("click", (e) => {
    const btn = e.target.closest(".seg-btn");
    if (btn) postJson("/api/settings", { fps: Number(btn.dataset.value) });
  });

  els.segFit.addEventListener("click", (e) => {
    const btn = e.target.closest(".seg-btn");
    if (btn) postJson("/api/settings", { fit_mode: btn.dataset.value });
  });

  els.btnSwitchCam.addEventListener("click", () => postJson("/api/switch-camera"));

  els.btnTorch.addEventListener("click", () => {
    const current = Boolean(lastState && lastState.settings.torch);
    postJson("/api/settings", { torch: !current });
  });

  els.btnFlipH.addEventListener("click", () => {
    const current = Boolean(lastState && lastState.settings.flip_h);
    postJson("/api/settings", { flip_h: !current });
  });

  els.btnFlipV.addEventListener("click", () => {
    const current = Boolean(lastState && lastState.settings.flip_v);
    postJson("/api/settings", { flip_v: !current });
  });

  els.btnRotate.addEventListener("click", () => {
    const current = Number((lastState && lastState.settings.rotation) || 0);
    postJson("/api/settings", { rotation: (current + 90) % 360 });
  });

  els.btnResetTransform.addEventListener("click", () => {
    postJson("/api/settings", { rotation: 0, flip_h: false, flip_v: false, zoom: 1.0 });
  });

  els.zoomSlider.addEventListener("pointerdown", () => (zoomDragging = true));
  els.zoomSlider.addEventListener("pointerup", () => (zoomDragging = false));
  els.zoomSlider.addEventListener("input", () => {
    const z = Number(els.zoomSlider.value);
    els.zoomValue.textContent = `${z.toFixed(1)}×`;
    postJson("/api/settings", { zoom: z });
  });
  els.zoomSlider.addEventListener("change", () => {
    zoomDragging = false;
    postJson("/api/settings", { zoom: Number(els.zoomSlider.value) });
  });

  els.togglePreview.addEventListener("change", () => {
    postJson("/api/settings", { preview_enabled: els.togglePreview.checked });
  });

  els.btnDisconnect.addEventListener("click", () => postJson("/api/disconnect"));
  els.btnRetryVcam.addEventListener("click", () => postJson("/api/vcam/retry"));

  els.vcamSelect.addEventListener("change", () => {
    const val = els.vcamSelect.value;
    if (!val || !val.includes("::")) return;
    const [backend, device] = val.split("::");
    postJson("/api/vcam/select", { backend, device });
  });

  // Audio controls
  els.toggleAudio.addEventListener("change", () => {
    postJson("/api/audio", { enabled: els.toggleAudio.checked });
  });

  els.audioDeviceSelect.addEventListener("change", () => {
    postJson("/api/audio", { device_id: Number(els.audioDeviceSelect.value) });
  });

  els.btnAudioMute.addEventListener("click", () => {
    const muted = Boolean(lastState && lastState.audio && lastState.audio.muted);
    postJson("/api/audio", { muted: !muted });
  });

  els.audioGainSlider.addEventListener("pointerdown", () => (gainDragging = true));
  els.audioGainSlider.addEventListener("pointerup", () => (gainDragging = false));
  els.audioGainSlider.addEventListener("input", () => {
    const pct = Number(els.audioGainSlider.value);
    els.audioGainValue.textContent = `${pct}%`;
    postJson("/api/audio", { gain: pct / 100 });
  });
  els.audioGainSlider.addEventListener("change", () => {
    gainDragging = false;
    postJson("/api/audio", { gain: Number(els.audioGainSlider.value) / 100 });
  });

  // Network & USB controls
  els.ipSelect.addEventListener("change", () => {
    postJson("/api/select-ip", { ip: els.ipSelect.value });
  });

  els.btnRefreshNet.addEventListener("click", async () => {
    const state = await postJson("/api/refresh-network");
    renderState(state);
  });

  els.btnRefreshUsb.addEventListener("click", async () => {
    const usb = await fetch("/api/usb/status").then((r) => r.json()).catch(() => null);
    if (usb) renderUsbSection(usb);
  });

  els.btnUsbConnect.addEventListener("click", async () => {
    els.btnUsbConnect.disabled = true;
    els.usbStatusBox.textContent = "Menghubungkan tunnel USB ADB...";
    const res = await postJson("/api/usb/connect", { launch_browser: true });
    els.btnUsbConnect.disabled = false;
    if (res && res.usb) renderUsbSection(res.usb);
  });

  els.btnUsbDisconnect.addEventListener("click", async () => {
    const res = await postJson("/api/usb/disconnect");
    if (res && res.usb) renderUsbSection(res.usb);
  });

  els.btnCopyUrl.addEventListener("click", async () => {
    if (!lastState) return;
    try {
      await navigator.clipboard.writeText(lastState.phone_url);
      els.btnCopyUrl.textContent = "Tersalin!";
      setTimeout(() => (els.btnCopyUrl.textContent = "Salin"), 1400);
    } catch (_) {
      els.btnCopyUrl.textContent = "Gagal";
      setTimeout(() => (els.btnCopyUrl.textContent = "Salin"), 1400);
    }
  });

  fetch("/api/state")
    .then((r) => r.json())
    .then(renderState)
    .catch(() => {});
  connectWebSocket();
})();
