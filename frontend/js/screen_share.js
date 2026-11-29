/**
 * Screen Share Capture Module
 * Uses standard browser navigator.mediaDevices.getDisplayMedia() to capture display,
 * renders frames onto a hidden canvas, compresses to JPEG Data URLs at ~10 FPS,
 * and streams them to the Python Local Media Agent via the WebSocket bridge.
 */

class ScreenShareManager {
  constructor(bridgeClient, canvasElement) {
    this.bridge = bridgeClient;
    this.canvas = canvasElement || document.getElementById("screen-capture-canvas");
    this.ctx = this.canvas ? this.canvas.getContext("2d") : null;
    this.stream = null;
    this.video = null;
    this.timer = null;
    this.isSharing = false;
    this.onEndedCallback = null;
    this.fps = 10;
  }

  /**
   * Start screen sharing.
   * @param {Function} onEnded - Callback when sharing is terminated
   * @returns {Promise<boolean>}
   */
  async start(onEnded = null) {
    if (this.isSharing) {
      return true;
    }

    this.onEndedCallback = onEnded;

    try {
      // 1. Prompt browser screen/window selection dialog
      this.stream = await navigator.mediaDevices.getDisplayMedia({
        video: {
          frameRate: { ideal: this.fps, max: 15 },
          width: { max: 1280 },
          height: { max: 720 },
        },
        audio: false,
      });

      // 2. Hidden video element to play incoming track
      this.video = document.createElement("video");
      this.video.srcObject = this.stream;
      this.video.autoplay = true;
      this.video.playsInline = true;
      await this.video.play();

      // 3. Listen for browser native 'Stop sharing' banner click
      const track = this.stream.getVideoTracks()[0];
      track.onended = () => {
        this.stop();
      };

      this.isSharing = true;

      // 4. Start periodic capture loop (100 ms = 10 FPS)
      const intervalMs = Math.round(1000 / this.fps);
      this.timer = setInterval(() => {
        this._captureAndSend();
      }, intervalMs);

      console.log("[ScreenShare] Started capturing screen stream @ 10 FPS");
      return true;
    } catch (err) {
      console.warn("[ScreenShare] User cancelled or error acquiring screen:", err);
      this.stop();
      return false;
    }
  }

  _captureAndSend() {
    if (!this.isSharing || !this.video || this.video.readyState < 2) {
      return;
    }

    const vw = this.video.videoWidth;
    const vh = this.video.videoHeight;
    if (vw === 0 || vh === 0) return;

    // Scale canvas to match source resolution (capped at 1280x720)
    if (this.canvas.width !== vw || this.canvas.height !== vh) {
      this.canvas.width = vw;
      this.canvas.height = vh;
    }

    // Draw video frame to offscreen canvas
    this.ctx.drawImage(this.video, 0, 0, vw, vh);

    // Compress to JPEG Data URL (quality 0.65)
    const dataUrl = this.canvas.toDataURL("image/jpeg", 0.65);

    // Push to agent over WebSocket bridge
    this.bridge.sendScreenFrame(dataUrl);
  }

  /**
   * Stop screen sharing and release media tracks.
   */
  stop() {
    if (!this.isSharing && !this.stream) return;

    if (this.timer) {
      clearInterval(this.timer);
      this.timer = null;
    }

    if (this.stream) {
      this.stream.getTracks().forEach((track) => track.stop());
      this.stream = null;
    }

    if (this.video) {
      this.video.pause();
      this.video.srcObject = null;
      this.video = null;
    }

    this.isSharing = false;
    console.log("[ScreenShare] Stopped screen share.");

    if (this.onEndedCallback) {
      this.onEndedCallback();
    }
  }
}

// Global instance export
window.screenShareManager = new ScreenShareManager(window.bridgeClient);
