(() => {
  const PRESETS = {
    "720p": { width: 1280, height: 720, bitrate: 3_000_000 },
    "1080p": { width: 1920, height: 1080, bitrate: 6_000_000 },
  };

  const USB_PKT_VIDEO_JPEG = 0x01;
  const USB_PKT_AUDIO_PCM16 = 0x02;

  const params = new URLSearchParams(location.search);
  const IS_USB_MODE =
    params.get("mode") === "usb" ||
    (location.protocol === "http:" &&
      (location.hostname === "localhost" || location.hostname === "127.0.0.1"));

  const els = {
    localVideo: document.getElementById("localVideo"),
    statusDot: document.getElementById("statusDot"),
    statusText: document.getElementById("statusText"),
    metaPill: document.getElementById("metaPill"),
    startOverlay: document.getElementById("startOverlay"),
    overlayMessage: document.getElementById("overlayMessage"),
    errorBox: document.getElementById("errorBox"),
    btnStartInitial: document.getElementById("btnStartInitial"),
    phoneResGroup: document.getElementById("phoneResGroup"),
    phoneFpsGroup: document.getElementById("phoneFpsGroup"),
    btnPhoneMic: document.getElementById("btnPhoneMic"),
    btnPhoneTorch: document.getElementById("btnPhoneTorch"),
    btnPhoneMirror: document.getElementById("btnPhoneMirror"),
    btnPhoneRotate: document.getElementById("btnPhoneRotate"),
    phoneRotLabel: document.getElementById("phoneRotLabel"),
    phoneZoomSlider: document.getElementById("phoneZoomSlider"),
    phoneZoomLabel: document.getElementById("phoneZoomLabel"),
    btnSwitchCamera: document.getElementById("btnSwitchCamera"),
    camCaption: document.getElementById("camCaption"),
    btnToggleStream: document.getElementById("btnToggleStream"),
    btnBlackout: document.getElementById("btnBlackout"),
    wakeLockInfo: document.getElementById("wakeLockInfo"),
    blackoutLayer: document.getElementById("blackoutLayer"),
  };

  const state = {
    facingMode: "environment",
    resolution: "720p",
    fps: 30,
    rotation: 0,
    flipH: false,
    zoom: 1.0,
    torch: false,
    audioEnabled: false,
    streaming: false,
    busy: false,
    capabilities: {
      torch: false,
      zoom_supported: false,
      zoom_min: 1.0,
      zoom_max: 4.0,
    },
  };

  let localStream = null;
  let pc = null;
  let ws = null;
  let usbMediaWs = null;
  let usbVideoTimer = null;
  let usbCanvas = null;
  let usbCtx = null;
  let usbEncodingBusy = false;
  let usbAudioCtx = null;
  let usbAudioProcessor = null;
  let wakeLock = null;

  function showError(msg) {
    if (!msg) {
      els.errorBox.classList.add("hidden");
      els.errorBox.textContent = "";
      return;
    }
    els.errorBox.textContent = msg;
    els.errorBox.classList.remove("hidden");
  }

  function setStatus(label, mode = "idle") {
    els.statusText.textContent = label;
    els.statusDot.className = "dot";
    if (mode === "live") els.statusDot.classList.add("live");
    if (mode === "error") els.statusDot.classList.add("error");
  }

  function updateUI() {
    const camLabel = state.facingMode === "user" ? "Depan" : "Belakang";
    const modeTag = IS_USB_MODE ? "⚡ USB" : "📶 Wi-Fi";
    els.camCaption.textContent = camLabel;
    els.metaPill.textContent = `${modeTag} · ${state.resolution} · ${state.fps} FPS`;
    els.localVideo.classList.toggle("mirrored", state.facingMode === "user");
    els.btnToggleStream.classList.toggle("streaming", state.streaming);

    els.phoneResGroup.querySelectorAll(".chip").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.value === state.resolution);
    });
    els.phoneFpsGroup.querySelectorAll(".chip").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.dataset.value) === state.fps);
    });

    els.btnPhoneMic.classList.toggle("active", state.audioEnabled);
    els.btnPhoneMic.textContent = state.audioEnabled ? "🎙️ Mic: ON" : "🎙️ Mic: Off";

    els.btnPhoneTorch.classList.toggle("active", state.torch);
    els.btnPhoneTorch.disabled =
      state.facingMode === "user" || (state.streaming && !state.capabilities.torch);

    els.btnPhoneMirror.classList.toggle("active", state.flipH);
    els.phoneRotLabel.textContent = `${state.rotation}°`;
    els.phoneZoomSlider.value = String(state.zoom);
    els.phoneZoomLabel.textContent = `${state.zoom.toFixed(1)}×`;
  }

  async function requestWakeLock() {
    if (!("wakeLock" in navigator)) {
      els.wakeLockInfo.textContent = "Tips: Matikan auto-lock layar di pengaturan HP";
      return;
    }
    try {
      wakeLock = await navigator.wakeLock.request("screen");
      els.wakeLockInfo.textContent = IS_USB_MODE
        ? "Mode USB ADB aktif · Wake Lock menyala"
        : "Wake Lock aktif — layar tidak akan mati otomatis";
      wakeLock.addEventListener("release", () => {
        wakeLock = null;
      });
    } catch (_) {
      els.wakeLockInfo.textContent = "Biarkan browser tetap terbuka saat meeting";
    }
  }

  async function releaseWakeLock() {
    if (wakeLock) {
      try {
        await wakeLock.release();
      } catch (_) {}
      wakeLock = null;
    }
  }

  function stopLocalTracks() {
    if (localStream) {
      localStream.getTracks().forEach((t) => t.stop());
      localStream = null;
    }
  }

  function inspectCapabilities(videoTrack) {
    state.capabilities = {
      torch: false,
      zoom_supported: false,
      zoom_min: 1.0,
      zoom_max: 4.0,
    };
    if (!videoTrack || typeof videoTrack.getCapabilities !== "function") return;
    try {
      const caps = videoTrack.getCapabilities();
      if (caps.torch) {
        state.capabilities.torch = true;
      }
      if (caps.zoom && typeof caps.zoom.max === "number" && caps.zoom.max > caps.zoom.min) {
        state.capabilities.zoom_supported = true;
        state.capabilities.zoom_min = Math.max(1.0, caps.zoom.min);
        state.capabilities.zoom_max = Math.min(8.0, caps.zoom.max);
      }
    } catch (_) {}
  }

  async function applyLiveTrackControls() {
    if (!localStream) return;
    const videoTrack = localStream.getVideoTracks()[0];
    if (!videoTrack || typeof videoTrack.applyConstraints !== "function") return;

    const adv = {};
    if (state.capabilities.torch) {
      adv.torch = Boolean(state.torch && state.facingMode === "environment");
    }
    if (state.capabilities.zoom_supported) {
      const clamped = Math.max(
        state.capabilities.zoom_min,
        Math.min(state.capabilities.zoom_max, state.zoom)
      );
      adv.zoom = clamped;
    }

    if (Object.keys(adv).length > 0) {
      try {
        await videoTrack.applyConstraints({ advanced: [adv] });
      } catch (_) {}
    }
  }

  async function acquireCameraStream() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error(
        "Browser memblokir akses kamera. Pastikan membuka link HTTPS (Wi-Fi) atau localhost (USB ADB)."
      );
    }

    stopLocalTracks();

    const preset = PRESETS[state.resolution] || PRESETS["720p"];
    const audioConstraint = state.audioEnabled
      ? {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        }
      : false;

    const preferredConstraints = {
      audio: audioConstraint,
      video: {
        facingMode: { ideal: state.facingMode },
        width: { ideal: preset.width },
        height: { ideal: preset.height },
        frameRate: { ideal: state.fps, max: state.fps },
      },
    };

    try {
      localStream = await navigator.mediaDevices.getUserMedia(preferredConstraints);
    } catch (err) {
      if (err.name === "OverconstrainedError" || err.name === "ConstraintNotSatisfiedError") {
        localStream = await navigator.mediaDevices.getUserMedia({
          audio: audioConstraint,
          video: { facingMode: { ideal: state.facingMode } },
        });
      } else {
        throw err;
      }
    }

    const videoTrack = localStream.getVideoTracks()[0];
    inspectCapabilities(videoTrack);
    await applyLiveTrackControls();

    els.localVideo.srcObject = localStream;
    try {
      await els.localVideo.play();
    } catch (_) {}

    return localStream;
  }

  // ------------------------------------------------------------------
  // Mode 1: Wi-Fi WebRTC (UDP H.264/VP8 + Opus)
  // ------------------------------------------------------------------

  async function configureSenderBitrate(sender) {
    if (!sender || typeof sender.getParameters !== "function") return;
    try {
      const params = sender.getParameters();
      if (!params.encodings || params.encodings.length === 0) {
        params.encodings = [{}];
      }
      const preset = PRESETS[state.resolution] || PRESETS["720p"];
      const multiplier = state.fps >= 60 ? 1.4 : 1.0;
      params.encodings[0].maxBitrate = Math.round(preset.bitrate * multiplier);
      params.encodings[0].maxFramerate = state.fps;
      params.degradationPreference = "maintain-framerate";
      await sender.setParameters(params);
    } catch (_) {}
  }

  function waitForIceGatheringComplete(peerConnection, timeoutMs = 1500) {
    if (peerConnection.iceGatheringState === "complete") {
      return Promise.resolve();
    }
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        peerConnection.removeEventListener("icegatheringstatechange", onChange);
        resolve();
      }, timeoutMs);

      function onChange() {
        if (peerConnection.iceGatheringState === "complete") {
          clearTimeout(timer);
          peerConnection.removeEventListener("icegatheringstatechange", onChange);
          resolve();
        }
      }
      peerConnection.addEventListener("icegatheringstatechange", onChange);
    });
  }

  async function startWebRTCStream(stream) {
    if (pc) {
      pc.close();
      pc = null;
    }

    pc = new RTCPeerConnection({ iceServers: [] });

    const videoTrack = stream.getVideoTracks()[0];
    const videoSender = pc.addTrack(videoTrack, stream);
    await configureSenderBitrate(videoSender);

    const audioTrack = stream.getAudioTracks()[0];
    if (audioTrack) {
      pc.addTrack(audioTrack, stream);
    }

    pc.onconnectionstatechange = () => {
      if (!pc) return;
      const conn = pc.connectionState;
      if (conn === "connected") {
        state.streaming = true;
        setStatus("LIVE (Wi-Fi)", "live");
        updateUI();
      } else if (conn === "connecting") {
        setStatus("Menghubungkan...", "idle");
      } else if (conn === "failed" || conn === "disconnected" || conn === "closed") {
        state.streaming = false;
        setStatus("Terputus", "error");
        updateUI();
      }
    };

    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    await waitForIceGatheringComplete(pc, 1500);

    const res = await fetch("/api/offer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        sdp: pc.localDescription.sdp,
        type: pc.localDescription.type,
      }),
    });

    if (!res.ok) {
      throw new Error(`Server menolak koneksi (${res.status})`);
    }

    const answer = await res.json();
    await pc.setRemoteDescription(new RTCSessionDescription(answer));
  }

  // ------------------------------------------------------------------
  // Mode 2: Pure USB ADB Binary WebSocket (Works Offline without Wi-Fi)
  // ------------------------------------------------------------------

  function stopUsbPipelines() {
    if (usbVideoTimer) {
      clearInterval(usbVideoTimer);
      usbVideoTimer = null;
    }
    if (usbAudioProcessor) {
      try {
        usbAudioProcessor.disconnect();
      } catch (_) {}
      usbAudioProcessor = null;
    }
    if (usbAudioCtx) {
      try {
        usbAudioCtx.close();
      } catch (_) {}
      usbAudioCtx = null;
    }
    if (usbMediaWs) {
      try {
        usbMediaWs.close();
      } catch (_) {}
      usbMediaWs = null;
    }
    usbEncodingBusy = false;
  }

  function startUsbAudioCapture(stream) {
    if (!state.audioEnabled) return;
    const audioTracks = stream.getAudioTracks();
    if (!audioTracks || audioTracks.length === 0) return;

    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      usbAudioCtx = new AudioCtx({ sampleRate: 48000 });
      const source = usbAudioCtx.createMediaStreamSource(stream);
      const processor = usbAudioCtx.createScriptProcessor(2048, 1, 1);
      usbAudioProcessor = processor;

      const sampleRate = usbAudioCtx.sampleRate || 48000;
      processor.onaudioprocess = (ev) => {
        if (!usbMediaWs || usbMediaWs.readyState !== WebSocket.OPEN) return;
        if (usbMediaWs.bufferedAmount > 256 * 1024) return;
        const input = ev.inputBuffer.getChannelData(0);
        const buf = new ArrayBuffer(5 + input.length * 2);
        const view = new DataView(buf);
        view.setUint8(0, USB_PKT_AUDIO_PCM16);
        view.setUint32(1, sampleRate, true);
        let offset = 5;
        for (let i = 0; i < input.length; i++) {
          const s = Math.max(-1, Math.min(1, input[i]));
          view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
          offset += 2;
        }
        usbMediaWs.send(buf);
      };

      source.connect(processor);
      // Connect to destination with zero-gain node so ScriptProcessor keeps firing cleanly
      const silentGain = usbAudioCtx.createGain();
      silentGain.gain.value = 0;
      processor.connect(silentGain);
      silentGain.connect(usbAudioCtx.destination);
    } catch (_) {}
  }

  async function startUsbMediaStream(stream) {
    stopUsbPipelines();
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const mediaWs = new WebSocket(`${proto}//${location.host}/ws/usb-media`);
    mediaWs.binaryType = "arraybuffer";
    usbMediaWs = mediaWs;

    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("Timeout koneksi USB media")), 4000);
      mediaWs.onopen = () => {
        clearTimeout(timer);
        resolve();
      };
      mediaWs.onerror = () => {
        clearTimeout(timer);
        reject(new Error("Gagal tersambung ke tunnel USB laptop."));
      };
    });

    mediaWs.onclose = () => {
      if (usbMediaWs === mediaWs) {
        stopUsbPipelines();
        state.streaming = false;
        setStatus("USB Terputus", "error");
        updateUI();
      }
    };

    if (!usbCanvas) {
      usbCanvas = document.createElement("canvas");
      usbCtx = usbCanvas.getContext("2d", { alpha: false });
    }

    const intervalMs = Math.max(16, Math.round(1000 / state.fps));
    usbVideoTimer = setInterval(() => {
      if (!usbMediaWs || usbMediaWs.readyState !== WebSocket.OPEN) return;
      if (usbEncodingBusy || usbMediaWs.bufferedAmount > 512 * 1024) return;
      const vw = els.localVideo.videoWidth;
      const vh = els.localVideo.videoHeight;
      if (!vw || !vh) return;

      if (usbCanvas.width !== vw || usbCanvas.height !== vh) {
        usbCanvas.width = vw;
        usbCanvas.height = vh;
      }
      usbCtx.drawImage(els.localVideo, 0, 0, vw, vh);
      usbEncodingBusy = true;

      usbCanvas.toBlob(
        async (blob) => {
          try {
            if (blob && usbMediaWs && usbMediaWs.readyState === WebSocket.OPEN) {
              const raw = new Uint8Array(await blob.arrayBuffer());
              const packet = new Uint8Array(1 + raw.length);
              packet[0] = USB_PKT_VIDEO_JPEG;
              packet.set(raw, 1);
              usbMediaWs.send(packet.buffer);
            }
          } catch (_) {
          } finally {
            usbEncodingBusy = false;
          }
        },
        "image/jpeg",
        0.84
      );
    }, intervalMs);

    startUsbAudioCapture(stream);
  }

  // ------------------------------------------------------------------
  // Unified Start / Stop / Reconfigure
  // ------------------------------------------------------------------

  async function startStreaming() {
    if (state.busy) return;
    state.busy = true;
    showError("");
    setStatus("Membuka kamera...", "idle");

    try {
      const stream = await acquireCameraStream();
      els.startOverlay.classList.add("hidden");
      setStatus("Menghubungkan...", "idle");

      if (IS_USB_MODE) {
        await startUsbMediaStream(stream);
      } else {
        await startWebRTCStream(stream);
      }

      state.streaming = true;
      setStatus(IS_USB_MODE ? "LIVE (USB)" : "LIVE (Wi-Fi)", "live");
      updateUI();
      sendPhoneState();
      await requestWakeLock();
    } catch (err) {
      let friendly = err.message || String(err);
      if (err.name === "NotAllowedError") {
        friendly =
          "Izin kamera/mikrofon ditolak. Aktifkan izin Kamera (dan Mic jika aktif) di pengaturan browser.";
      } else if (err.name === "NotFoundError") {
        friendly = "Kamera tidak ditemukan di perangkat ini.";
      } else if (err.name === "NotReadableError") {
        friendly = "Kamera sedang dipakai aplikasi lain. Tutup aplikasi kamera lain lalu coba lagi.";
      }
      showError(friendly);
      els.startOverlay.classList.remove("hidden");
      setStatus("Gagal", "error");
      state.streaming = false;
      updateUI();
    } finally {
      state.busy = false;
    }
  }

  async function stopStreaming() {
    stopUsbPipelines();
    if (pc) {
      try {
        pc.close();
      } catch (_) {}
      pc = null;
    }
    stopLocalTracks();
    els.localVideo.srcObject = null;
    state.streaming = false;
    await releaseWakeLock();
    setStatus("Berhenti", "idle");
    els.startOverlay.classList.remove("hidden");
    els.overlayMessage.textContent = "Streaming dihentikan. Tekan tombol di bawah untuk mulai lagi.";
    updateUI();
  }

  async function reconfigureCamera({ notifyServer = true, audioChanged = false } = {}) {
    if (state.busy) return;
    updateUI();

    if (!state.streaming && !localStream) {
      if (notifyServer) sendPhoneState();
      return;
    }

    // Untuk perubahan audio atau mode USB FPS/audio, restart pipeline agar track sinkron bersih
    if (audioChanged || IS_USB_MODE) {
      if (notifyServer) sendPhoneState();
      if (state.streaming) {
        stopUsbPipelines();
        await startStreaming();
      } else {
        await acquireCameraStream();
      }
      return;
    }

    state.busy = true;
    try {
      const newStream = await acquireCameraStream();
      const newTrack = newStream.getVideoTracks()[0];

      if (pc && pc.connectionState !== "closed" && pc.connectionState !== "failed") {
        const videoSender = pc
          .getSenders()
          .find((s) => s.track === null || (s.track && s.track.kind === "video"));
        if (videoSender && typeof videoSender.replaceTrack === "function") {
          await videoSender.replaceTrack(newTrack);
          await configureSenderBitrate(videoSender);
          state.busy = false;
          updateUI();
          if (notifyServer) sendPhoneState();
          return;
        }
      }

      state.busy = false;
      if (state.streaming) {
        await startStreaming();
      }
    } catch (err) {
      state.busy = false;
      showError(err.message || "Gagal mengganti pengaturan kamera.");
      els.startOverlay.classList.remove("hidden");
    }
  }

  function sendPhoneState() {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(
        JSON.stringify({
          type: "phone_state",
          facing_mode: state.facingMode,
          resolution: state.resolution,
          fps: state.fps,
          rotation: state.rotation,
          flip_h: state.flipH,
          zoom: state.zoom,
          torch: state.torch,
          audio_enabled: state.audioEnabled,
          capabilities: state.capabilities,
        })
      );
    }
  }

  function connectControlWebSocket() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}/ws/phone`);

    ws.onopen = () => {
      sendPhoneState();
    };

    ws.onmessage = async (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === "state" && msg.settings) {
          state.rotation = Number(msg.settings.rotation || 0);
          state.flipH = Boolean(msg.settings.flip_h);
          if (!state.streaming) {
            state.resolution = msg.settings.resolution || state.resolution;
            state.fps = msg.settings.fps || state.fps;
            state.facingMode = msg.settings.facing_mode || state.facingMode;
            state.audioEnabled = Boolean(msg.settings.audio_enabled);
            state.zoom = Number(msg.settings.zoom || 1.0);
          }
          updateUI();
        } else if (msg.type === "command") {
          if (msg.action === "switch_camera") {
            state.facingMode =
              (msg.data && msg.data.facing_mode) ||
              (state.facingMode === "environment" ? "user" : "environment");
            if (state.facingMode === "user") state.torch = false;
            await reconfigureCamera({ notifyServer: true });
          } else if (msg.action === "apply_settings" && msg.data) {
            let needReacquire = false;
            let audioChanged = false;
            let liveTrackChanged = false;

            if (msg.data.resolution && msg.data.resolution !== state.resolution) {
              state.resolution = msg.data.resolution;
              needReacquire = true;
            }
            if (msg.data.fps && Number(msg.data.fps) !== state.fps) {
              state.fps = Number(msg.data.fps);
              needReacquire = true;
            }
            if (msg.data.facing_mode && msg.data.facing_mode !== state.facingMode) {
              state.facingMode = msg.data.facing_mode;
              if (state.facingMode === "user") state.torch = false;
              needReacquire = true;
            }
            if (
              typeof msg.data.audio_enabled === "boolean" &&
              msg.data.audio_enabled !== state.audioEnabled
            ) {
              state.audioEnabled = msg.data.audio_enabled;
              audioChanged = true;
              needReacquire = true;
            }
            if (typeof msg.data.zoom === "number" && msg.data.zoom !== state.zoom) {
              state.zoom = msg.data.zoom;
              liveTrackChanged = true;
            }
            if (typeof msg.data.torch === "boolean" && msg.data.torch !== state.torch) {
              state.torch = msg.data.torch;
              liveTrackChanged = true;
            }

            updateUI();
            if (needReacquire) {
              await reconfigureCamera({ notifyServer: true, audioChanged });
            } else if (liveTrackChanged) {
              await applyLiveTrackControls();
            }
          } else if (msg.action === "disconnect") {
            await stopStreaming();
          }
        }
      } catch (_) {}
    };

    ws.onclose = () => {
      setTimeout(connectControlWebSocket, 2000);
    };
  }

  // Event listeners
  els.btnStartInitial.addEventListener("click", startStreaming);

  els.btnToggleStream.addEventListener("click", () => {
    if (state.streaming) {
      stopStreaming();
    } else {
      startStreaming();
    }
  });

  els.btnSwitchCamera.addEventListener("click", async () => {
    state.facingMode = state.facingMode === "environment" ? "user" : "environment";
    if (state.facingMode === "user") state.torch = false;
    await reconfigureCamera({ notifyServer: true });
  });

  els.phoneResGroup.addEventListener("click", async (e) => {
    const btn = e.target.closest(".chip");
    if (!btn || btn.dataset.value === state.resolution) return;
    state.resolution = btn.dataset.value;
    await reconfigureCamera({ notifyServer: true });
  });

  els.phoneFpsGroup.addEventListener("click", async (e) => {
    const btn = e.target.closest(".chip");
    if (!btn || Number(btn.dataset.value) === state.fps) return;
    state.fps = Number(btn.dataset.value);
    await reconfigureCamera({ notifyServer: true });
  });

  els.btnPhoneMic.addEventListener("click", async () => {
    state.audioEnabled = !state.audioEnabled;
    await reconfigureCamera({ notifyServer: true, audioChanged: true });
  });

  els.btnPhoneTorch.addEventListener("click", async () => {
    state.torch = !state.torch;
    updateUI();
    await applyLiveTrackControls();
    sendPhoneState();
  });

  els.btnPhoneMirror.addEventListener("click", () => {
    state.flipH = !state.flipH;
    updateUI();
    sendPhoneState();
  });

  els.btnPhoneRotate.addEventListener("click", () => {
    state.rotation = (state.rotation + 90) % 360;
    updateUI();
    sendPhoneState();
  });

  els.phoneZoomSlider.addEventListener("input", async () => {
    state.zoom = Number(els.phoneZoomSlider.value);
    els.phoneZoomLabel.textContent = `${state.zoom.toFixed(1)}×`;
    await applyLiveTrackControls();
    sendPhoneState();
  });

  els.btnBlackout.addEventListener("click", () => {
    els.blackoutLayer.classList.remove("hidden");
  });

  els.blackoutLayer.addEventListener("click", () => {
    els.blackoutLayer.classList.add("hidden");
  });

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && state.streaming && !wakeLock) {
      requestWakeLock();
    }
  });

  if (IS_USB_MODE) {
    els.overlayMessage.textContent =
      "Mode Kabel USB (ADB) terdeteksi! Tekan tombol di bawah untuk langsung streaming tanpa lag.";
  }

  updateUI();
  connectControlWebSocket();
})();
