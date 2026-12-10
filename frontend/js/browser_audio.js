/**
 * Browser Web Audio Capture & Playback Engine
 * Used when connected through the cloud browser gateway so any machine can join
 * with zero local Python agent installed.
 */

class BrowserAudioEngine {
  constructor() {
    this.targetSampleRate = 48000;
    this.frameSamples = 960; // 20 ms at 48 kHz
    this.batchSamples = 1920; // 40 ms per WebSocket message
    this.captureStream = null;
    this.captureCtx = null;
    this.captureSource = null;
    this.captureProcessor = null;
    this.captureSink = null;
    this.captureRequest = null;
    this.pendingSamples = [];

    this.playbackCtx = null;
    this.nextPlayTimeBySender = new Map();
  }

  _arrayBufferToBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    let binary = "";
    for (let i = 0; i < bytes.length; i += 1) {
      binary += String.fromCharCode(bytes[i]);
    }
    return btoa(binary);
  }

  _base64ToInt16Array(b64) {
    const binary = atob(b64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    return new Int16Array(bytes.buffer);
  }

  _resampleToTarget(input, sourceRate) {
    if (sourceRate === this.targetSampleRate) {
      return input;
    }
    const ratio = sourceRate / this.targetSampleRate;
    const outLen = Math.max(1, Math.floor(input.length / ratio));
    const output = new Float32Array(outLen);
    for (let i = 0; i < outLen; i += 1) {
      const pos = i * ratio;
      const idx = Math.floor(pos);
      const frac = pos - idx;
      const s0 = input[idx] || 0;
      const s1 = input[Math.min(idx + 1, input.length - 1)] || 0;
      output[i] = s0 + (s1 - s0) * frac;
    }
    return output;
  }

  ensurePlaybackContext() {
    if (!this.playbackCtx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return null;
      try {
        this.playbackCtx = new AudioCtx({ sampleRate: this.targetSampleRate });
      } catch (e) {
        this.playbackCtx = new AudioCtx();
      }
    }
    if (this.playbackCtx.state === "suspended") {
      this.playbackCtx.resume().catch(() => {});
    }
    return this.playbackCtx;
  }

  async startCapture() {
    this.stopCapture();
    const requestToken = Symbol();
    this.captureRequest = requestToken;

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      if (this.captureRequest !== requestToken) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }

      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;

      let ctx;
      try {
        ctx = new AudioCtx({ sampleRate: this.targetSampleRate });
      } catch (e) {
        ctx = new AudioCtx();
      }
      await ctx.resume();
      if (this.captureRequest !== requestToken) {
        stream.getTracks().forEach((t) => t.stop());
        ctx.close().catch(() => {});
        return;
      }

      this.captureStream = stream;
      this.captureCtx = ctx;
      this.pendingSamples = [];

      const source = ctx.createMediaStreamSource(stream);
      const processor = ctx.createScriptProcessor(2048, 1, 1);
      const silentGain = ctx.createGain();
      silentGain.gain.value = 0;

      processor.onaudioprocess = (event) => {
        if (this.captureRequest !== requestToken) return;
        const input = event.inputBuffer.getChannelData(0);
        const resampled = this._resampleToTarget(input, ctx.sampleRate);

        for (let i = 0; i < resampled.length; i += 1) {
          const clamped = Math.max(-1, Math.min(1, resampled[i]));
          const sample = clamped < 0 ? clamped * 32768 : clamped * 32767;
          this.pendingSamples.push(sample | 0);
        }

        while (this.pendingSamples.length >= this.batchSamples) {
          const chunk = this.pendingSamples.splice(0, this.batchSamples);
          const pcm16 = new Int16Array(chunk);
          const b64 = this._arrayBufferToBase64(pcm16.buffer);
          window.bridgeClient.sendMediaEvent("send_audio_frame", { audio_data: b64 });
        }
      };

      source.connect(processor);
      processor.connect(silentGain);
      silentGain.connect(ctx.destination);

      this.captureSource = source;
      this.captureProcessor = processor;
      this.captureSink = silentGain;
    } catch (err) {
      if (this.captureRequest === requestToken) {
        console.warn("[BrowserAudio] Microphone capture unavailable:", err.message);
        this.stopCapture();
      }
    }
  }

  stopCapture() {
    this.captureRequest = null;
    this.pendingSamples = [];
    if (this.captureProcessor) {
      this.captureProcessor.onaudioprocess = null;
      try { this.captureProcessor.disconnect(); } catch (e) {}
      this.captureProcessor = null;
    }
    if (this.captureSource) {
      try { this.captureSource.disconnect(); } catch (e) {}
      this.captureSource = null;
    }
    if (this.captureSink) {
      try { this.captureSink.disconnect(); } catch (e) {}
      this.captureSink = null;
    }
    if (this.captureStream) {
      this.captureStream.getTracks().forEach((t) => t.stop());
      this.captureStream = null;
    }
    if (this.captureCtx) {
      this.captureCtx.close().catch(() => {});
      this.captureCtx = null;
    }
  }

  playRemoteAudio(senderId, sampleRate, audioBase64) {
    if (!audioBase64) return;
    const ctx = this.ensurePlaybackContext();
    if (!ctx) return;

    const pcm16 = this._base64ToInt16Array(audioBase64);
    if (!pcm16.length) return;

    const rate = sampleRate || this.targetSampleRate;
    const audioBuffer = ctx.createBuffer(1, pcm16.length, rate);
    const channel = audioBuffer.getChannelData(0);
    for (let i = 0; i < pcm16.length; i += 1) {
      channel[i] = pcm16[i] / 32768.0;
    }

    const key = String(senderId);
    const now = ctx.currentTime;
    let nextTime = this.nextPlayTimeBySender.get(key) || 0;
    if (nextTime < now || nextTime > now + 0.35) {
      nextTime = now + 0.04;
    }

    const source = ctx.createBufferSource();
    source.buffer = audioBuffer;
    source.connect(ctx.destination);
    source.start(nextTime);
    this.nextPlayTimeBySender.set(key, nextTime + audioBuffer.duration);
  }

  resetPlayback() {
    this.nextPlayTimeBySender.clear();
    if (this.playbackCtx) {
      this.playbackCtx.close().catch(() => {});
      this.playbackCtx = null;
    }
  }
}

window.browserAudio = new BrowserAudioEngine();
