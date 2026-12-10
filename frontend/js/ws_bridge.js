/**
 * WebSocket Bridge Client
 * Communicates with the local Python Media Agent daemon running on ws://127.0.0.1:8765.
 */

class WebSocketBridgeClient {
  constructor(url = null) {
    this.gatewayMode = "local";
    if (!url) {
      let host = "127.0.0.1";
      let port = "8765";
      let scheme = "ws";
      let explicitUrl = null;
      try {
        if (typeof window !== "undefined" && window.location) {
          const params = window.location.search ? new URLSearchParams(window.location.search) : null;
          explicitUrl = params ? params.get("ws_url") : null;
          const hasHostOverride = Boolean(params && (params.get("ws_host") || params.get("host")));
          const locHost = window.location.hostname || "";
          const isLocalOrigin = !locHost || locHost === "localhost" || locHost === "127.0.0.1" || locHost === "::1";

          if (explicitUrl) {
            this.url = explicitUrl;
          } else if (!isLocalOrigin && !hasHostOverride && window.CNSAAT_CONFIG && window.CNSAAT_CONFIG.gatewayUrl) {
            this.url = window.CNSAAT_CONFIG.gatewayUrl;
          } else {
            if (window.location.protocol === "https:") {
              scheme = "wss";
            }
            if (!isLocalOrigin) {
              host = locHost;
            }
            if (params) {
              port = params.get("ws_port") || params.get("port") || port;
              host = params.get("ws_host") || params.get("host") || host;
              if (params.get("scheme")) {
                scheme = params.get("scheme");
              }
            }
          }
        }
      } catch (e) {
        // Fallback to default
      }
      if (!this.url) {
        this.url = `${scheme}://${host}:${port}`;
      }
    } else {
      this.url = url;
    }
    this.ws = null;
    this.isAuthenticated = false;
    try {
      this.bridgeToken = (typeof localStorage !== "undefined" && localStorage.getItem("cns_bridge_token")) || "dev_token_123";
    } catch (e) {
      this.bridgeToken = "dev_token_123";
    }
    this.listeners = new Map();
    this.pendingRequests = new Map(); // action -> { resolve }
    this.reconnectTimer = null;
    this.reconnectIntervalMs = 1000;
    this.heartbeatTimer = null;
    this.heartbeatIntervalMs = 25000;
  }

  /**
   * Register an event listener for bridge events.
   * @param {string} event - Event name (e.g. 'local_video_frame', 'remote_video_frame', 'chat_message')
   * @param {Function} callback - Event handler
   */
  on(event, callback) {
    if (!this.listeners.has(event)) {
      this.listeners.set(event, []);
    }
    this.listeners.get(event).push(callback);
  }

  off(event, callback) {
    const handlers = this.listeners.get(event);
    if (handlers) {
      this.listeners.set(event, handlers.filter((fn) => fn !== callback));
    }
  }

  /**
   * Emit an event internally to registered listeners.
   */
  emit(event, ...args) {
    const handlers = this.listeners.get(event);
    if (handlers) {
      handlers.forEach((fn) => {
        try {
          fn(...args);
        } catch (err) {
          console.error(`[WSBridge] Error in '${event}' listener:`, err);
        }
      });
    }
  }

  /**
   * Connect to the local WebSocket server.
   * @param {string} token - Optional authentication token
   */
  connect(token = null) {
    if (token) {
      this.bridgeToken = token;
      try {
        if (typeof localStorage !== "undefined") {
          localStorage.setItem("cns_bridge_token", token);
        }
      } catch (e) {}
    }

    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }

    console.log(`[WSBridge] Connecting to ${this.url}...`);
    this.emit("status_change", { status: "connecting", message: "Connecting bridge" });

    try {
      this.ws = new WebSocket(this.url);
    } catch (e) {
      console.warn("[WSBridge] Failed to construct WebSocket:", e);
      this._scheduleReconnect();
      return;
    }

    this.ws.onopen = () => {
      console.log("[WSBridge] Socket opened. Performing token authentication...");
      // Send auth handshake
      this.ws.send(JSON.stringify({
        action: "auth",
        token: this.bridgeToken || ""
      }));
    };

    this.ws.onmessage = (event) => {
      this._handleMessage(event.data);
    };

    this.ws.onerror = (err) => {
      console.warn("[WSBridge] Socket error:", err);
    };

    this.ws.onclose = (event) => {
      console.log(`[WSBridge] Socket closed (code=${event.code}, reason=${event.reason})`);
      this.isAuthenticated = false;
      this._stopHeartbeat();
      this.emit("status_change", {
        status: "disconnected",
        message: event.code === 1008 ? "Bridge token rejected" : "Bridge offline"
      });
      this._scheduleReconnect();
    };
  }

  _startHeartbeat() {
    this._stopHeartbeat();
    this.heartbeatTimer = setInterval(() => {
      if (this.isAuthenticated && this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify({ action: "gateway_ping" }));
      }
    }, this.heartbeatIntervalMs);
  }

  _stopHeartbeat() {
    if (this.heartbeatTimer) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  _scheduleReconnect() {
    if (this.reconnectTimer) return;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, this.reconnectIntervalMs);
  }

  _handleMessage(raw) {
    let msg;
    try {
      msg = JSON.parse(raw);
    } catch (e) {
      console.error("[WSBridge] Received unparseable JSON:", raw);
      return;
    }

    const type = msg.type;

    // 1. Auth Handshake Responses
    if (type === "auth_ok") {
      this.isAuthenticated = true;
      this.gatewayMode = msg.mode || "local";
      if (this.gatewayMode === "browser_gateway") {
        this._startHeartbeat();
      }
      const label = this.gatewayMode === "browser_gateway" ? "Cloud connected" : "Bridge connected";
      console.log(`[WSBridge] Authenticated successfully (${this.gatewayMode}).`);
      this.emit("status_change", { status: "connected", message: label });
      this.emit("authenticated", msg);
      return;
    }

    if (type === "gateway_pong") {
      return;
    }

    if (type === "auth_error") {
      this.isAuthenticated = false;
      this.emit("status_change", { status: "auth_error", message: msg.message || "Bridge auth failed" });
      return;
    }

    // 2. Correlated Action Responses
    if (type === "action_response") {
      const action = msg.action;
      if (this.pendingRequests.has(action)) {
        const { resolve } = this.pendingRequests.get(action);
        this.pendingRequests.delete(action);
        resolve(msg);
      }
      this.emit("action_response", msg);
      return;
    }

    // 3. Media Streams
    if (type === "local_video_frame") {
      this.emit("local_video_frame", msg.frame_data);
      return;
    }

    if (type === "remote_video_frame") {
      this.emit("remote_video_frame", {
        senderId: msg.sender_id,
        streamType: msg.stream_type,
        frameData: msg.frame_data,
      });
      return;
    }

    if (type === "remote_audio_frame") {
      this.emit("remote_audio_frame", {
        senderId: msg.sender_id,
        sampleRate: msg.sample_rate || 48000,
        audioData: msg.audio_data,
      });
      return;
    }

    // 4. Server Broadcast Events
    if (type === "chat_message") {
      this.emit("chat_message", msg.payload || msg);
      return;
    }

    if (type === "participant_joined") {
      this.emit("participant_joined", msg.payload || msg);
      return;
    }

    if (type === "participant_left") {
      this.emit("participant_left", msg.payload || msg);
      return;
    }

    if (type === "room_state") {
      this.emit("room_state", msg.payload || msg);
      return;
    }

    if (type === "peer_mute_state" || type === "mute_state") {
      this.emit("peer_mute_state", msg.payload || msg);
      return;
    }

    if (type === "stats_update") {
      this.emit("stats_update", msg.stats);
      return;
    }

    if (type === "mute_state_updated") {
      const request = this.pendingRequests.get(msg.action);
      if (request) {
        this.pendingRequests.delete(msg.action);
        request.resolve(msg);
      }
      this.emit("mute_state_updated", msg);
      return;
    }

    if (type === "kicked") {
      this.emit("kicked", msg.message);
      return;
    }

    if (type === "room_ended") {
      this.emit("room_ended", msg.message);
      return;
    }

    if (type === "join_approval_request") {
      this.emit("join_approval_request", msg.payload || msg);
      return;
    }

    if (type === "pending_list_updated") {
      this.emit("pending_list_updated", msg.payload || msg);
      return;
    }

    if (type === "join_approved") {
      this.emit("join_approved", msg.payload || msg);
      return;
    }

    if (type === "join_declined") {
      this.emit("join_declined", msg.payload || msg);
      return;
    }

    // General fallback
    this.emit(type, msg);
  }

  _ensureConnected(timeoutMs = 10000) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN && this.isAuthenticated) {
      return Promise.resolve();
    }
    return new Promise((resolve, reject) => {
      if (this.reconnectTimer) {
        clearTimeout(this.reconnectTimer);
        this.reconnectTimer = null;
      }
      const onAuth = () => {
        clearTimeout(timer);
        this.off("authenticated", onAuth);
        resolve();
      };
      const timer = setTimeout(() => {
        this.off("authenticated", onAuth);
        reject(new Error("WebSocket is still connecting. Wait a moment and try again."));
      }, timeoutMs);
      this.on("authenticated", onAuth);
      this.connect();
    });
  }

  /**
   * Dispatch an action to the local media agent and return a Promise for the response.
   * @param {string} action - Action name (e.g. 'login', 'create_room', 'join_room')
   * @param {Object} data - Parameters payload
   * @returns {Promise<Object>}
   */
  async sendAction(action, data = {}) {
    await this._ensureConnected();
    return new Promise((resolve, reject) => {
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
        return reject(new Error("WebSocket is not connected to media gateway."));
      }

      const request = { resolve: (result) => {
        clearTimeout(timer);
        resolve(result);
      } };
      this.pendingRequests.set(action, request);
      const timer = setTimeout(() => {
        if (this.pendingRequests.get(action) === request) {
          this.pendingRequests.delete(action);
        }
        reject(new Error(`Timed out waiting for response to '${action}'`));
      }, 10000);
      this.sendMediaEvent(action, data);
    });
  }

  sendMediaEvent(action, data = {}) {
    if (this.ws?.readyState !== WebSocket.OPEN) {
      return;
    }
    const buffered = this.ws.bufferedAmount || 0;
    if ((action === "send_camera_frame" || action === "send_screen_frame") && buffered > 131072) {
      return;
    }
    if (action === "send_audio_frame" && buffered > 262144) {
      return;
    }
    this.ws.send(JSON.stringify({ action, ...data }));
  }

  /**
   * Send screen share Base64 JPEG frame without awaiting correlated response.
   */
  sendScreenFrame(base64Data) {
    this.sendMediaEvent("send_screen_frame", { frame_data: base64Data });
  }
}

// Global instance export
window.bridgeClient = new WebSocketBridgeClient();
