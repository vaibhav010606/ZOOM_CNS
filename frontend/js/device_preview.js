class MeetingDevicePreview {
  constructor() {
    this.video = document.getElementById("preview-camera");
    this.placeholder = document.getElementById("preview-camera-placeholder");
    this.cameraStatus = document.getElementById("preview-camera-status");
    this.micStatus = document.getElementById("preview-mic-status");
    this.meter = document.getElementById("preview-mic-level");
    this.cameraButton = document.getElementById("btn-preview-camera");
    this.micButton = document.getElementById("btn-preview-mic");
    this.streams = new Map();
    this.requests = new Map();
    this.busy = false;
    this.cameraButton.addEventListener("click", () => this.toggle("video"));
    this.micButton.addEventListener("click", () => this.toggle("audio"));
  }

  setBusy(busy) {
    this.busy = busy;
    this.cameraButton.disabled = busy || this.requests.has("video");
    this.micButton.disabled = busy || this.requests.has("audio");
  }

  isEnabled(kind) {
    return this.streams.has(kind);
  }

  async toggle(kind) {
    if (this.streams.has(kind)) {
      this.stop(kind);
      return;
    }

    const request = Symbol();
    const status = kind === "video" ? this.cameraStatus : this.micStatus;
    const name = kind === "video" ? "Camera" : "Microphone";
    this.requests.set(kind, request);
    this.setBusy(this.busy);
    status.textContent = `Requesting ${name.toLowerCase()} access`;
    let stream;
    try {
      const constraints = kind === "video"
        ? { video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" } }
        : { audio: true };
      stream = await navigator.mediaDevices.getUserMedia(constraints);
      if (this.requests.get(kind) !== request) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      this.streams.set(kind, stream);
      stream.getTracks()[0].addEventListener("ended", () => {
        if (this.streams.get(kind) === stream) this.stop(kind, `${name} disconnected`);
      });
      if (kind === "video") {
        this.video.srcObject = stream;
        await this.video.play();
        if (this.requests.get(kind) !== request) return;
        this.video.classList.remove("hidden");
        this.placeholder.classList.add("hidden");
        this.cameraButton.textContent = "Camera on";
        this.cameraButton.setAttribute("aria-pressed", "true");
      } else {
        this.startMeter(stream);
        this.micButton.textContent = "Mic on";
        this.micButton.setAttribute("aria-pressed", "true");
        status.textContent = "Speak to check your mic";
      }
    } catch (error) {
      if (this.requests.get(kind) === request) {
        const denied = error.name === "NotAllowedError";
        this.stop(kind, denied ? `${name} access blocked` : `${name} unavailable`);
      }
    } finally {
      if (this.requests.get(kind) === request) {
        this.requests.delete(kind);
        this.setBusy(this.busy);
      }
    }
  }

  startMeter(stream) {
    this.audioContext = new AudioContext();
    this.audioContext.resume().catch(() => {});
    const analyser = this.audioContext.createAnalyser();
    const source = this.audioContext.createMediaStreamSource(stream);
    source.connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    const update = () => {
      analyser.getFloatTimeDomainData(samples);
      const rms = Math.sqrt(samples.reduce((sum, sample) => sum + sample * sample, 0) / samples.length);
      this.meter.value = Math.min(1, rms * 4);
      this.meterFrame = requestAnimationFrame(update);
    };
    update();
  }

  takeCamera() {
    const stream = this.streams.get("video");
    this.streams.delete("video");
    this.stop("video");
    return stream;
  }

  stop(kind, message) {
    this.requests.delete(kind);
    this.streams.get(kind)?.getTracks().forEach((track) => track.stop());
    this.streams.delete(kind);
    if (kind === "video") {
      this.video.srcObject = null;
      this.video.classList.add("hidden");
      this.placeholder.classList.remove("hidden");
      this.cameraButton.setAttribute("aria-pressed", "false");
      this.cameraButton.textContent = "Camera off";
      this.cameraStatus.textContent = message || "Camera off";
    } else {
      cancelAnimationFrame(this.meterFrame);
      this.audioContext?.close().catch(() => {});
      this.audioContext = null;
      this.meter.value = 0;
      this.micButton.setAttribute("aria-pressed", "false");
      this.micButton.textContent = "Mic off";
      this.micStatus.textContent = message || "Mic off";
    }
    this.setBusy(this.busy);
  }
}
