/**
 * Main Application Orchestration
 * Coordinates DOM interactions, views, video rendering, chat, and room state.
 */

document.addEventListener("DOMContentLoaded", () => {
  // -------------------------------------------------------------
  // Application State
  // -------------------------------------------------------------
  const state = {
    currentUser: null,        // { userId, username }
    currentRoom: null,        // { roomId, title, isHost }
    isAudioMuted: false,
    isVideoMuted: false,
    isScreenSharing: false,
    peers: new Map(),         // numericSenderId -> { name, tileIndex, lastSeen }
    callStartTime: null,
    callTimerInterval: null,
    unreadChats: 0,
    isSidebarOpen: false,
  };

  // Video Tile Elements Pool (Local + up to 3 peers)
  const peerTiles = [
    {
      tile: document.getElementById("tile-peer-1"),
      canvas: document.getElementById("canvas-peer-1"),
      avatar: document.getElementById("avatar-peer-1"),
      name: document.getElementById("name-peer-1"),
      mic: document.getElementById("mic-peer-1"),
      assignedId: null,
    },
    {
      tile: document.getElementById("tile-peer-2"),
      canvas: document.getElementById("canvas-peer-2"),
      avatar: document.getElementById("avatar-peer-2"),
      name: document.getElementById("name-peer-2"),
      mic: document.getElementById("mic-peer-2"),
      assignedId: null,
    },
    {
      tile: document.getElementById("tile-peer-3"),
      canvas: document.getElementById("canvas-peer-3"),
      avatar: document.getElementById("avatar-peer-3"),
      name: document.getElementById("name-peer-3"),
      mic: document.getElementById("mic-peer-3"),
      assignedId: null,
    },
  ];

  // Local Tile Elements
  const localTile = document.getElementById("tile-local");
  const localCanvas = document.getElementById("canvas-local");
  const localAvatar = document.getElementById("avatar-local");
  const localMicBadge = document.getElementById("local-mic-badge");
  const localHostTag = document.getElementById("local-host-tag");
  const videoGrid = document.getElementById("video-grid");

  // Bridge Status & Headers
  const statusPill = document.getElementById("bridge-status-pill");
  const statusText = document.getElementById("bridge-status-text");
  const profileBadge = document.getElementById("user-profile-badge");
  const profileUsername = document.getElementById("profile-username");
  const btnLogout = document.getElementById("btn-logout");
  const notificationBanner = document.getElementById("notification-banner");
  const notificationText = document.getElementById("notification-text");

  // Views
  const viewAuth = document.getElementById("view-auth");
  const viewDashboard = document.getElementById("view-dashboard");
  const viewCall = document.getElementById("view-call");

  // Auth Elements
  const tabBtnLogin = document.getElementById("tab-btn-login");
  const tabBtnRegister = document.getElementById("tab-btn-register");
  const formLogin = document.getElementById("form-login");
  const formRegister = document.getElementById("form-register");
  const authErrorMsg = document.getElementById("auth-error-msg");
  const bridgeTokenInput = document.getElementById("bridge-token-input");

  // Dashboard Elements
  const formCreateRoom = document.getElementById("form-create-room");
  const formJoinRoom = document.getElementById("form-join-room");
  const dashErrorMsg = document.getElementById("dash-error-msg");

  // Call Header Elements
  const callTitleDisplay = document.getElementById("call-title-display");
  const callRoomIdDisplay = document.getElementById("call-room-id-display");
  const btnCopyRoomId = document.getElementById("btn-copy-room-id");
  const callTimer = document.getElementById("call-timer");

  // In-Call Controls
  const btnToggleMic = document.getElementById("btn-toggle-mic");
  const btnToggleCam = document.getElementById("btn-toggle-cam");
  const btnToggleScreen = document.getElementById("btn-toggle-screen");
  const btnToggleChat = document.getElementById("btn-toggle-chat");
  const btnToggleParticipants = document.getElementById("btn-toggle-participants");
  const btnToggleStats = document.getElementById("btn-toggle-stats");
  const btnLeaveCall = document.getElementById("btn-leave-call");
  const btnHostEndCall = document.getElementById("btn-host-end-call");
  const chatBadge = document.getElementById("chat-badge");

  // Sidebar Elements
  const callSidebar = document.getElementById("call-sidebar");
  const btnCloseSidebar = document.getElementById("btn-close-sidebar");
  const sideTabChat = document.getElementById("side-tab-chat");
  const sideTabParticipants = document.getElementById("side-tab-participants");
  const sideTabStats = document.getElementById("side-tab-stats");
  const paneChat = document.getElementById("pane-chat");
  const paneParticipants = document.getElementById("pane-participants");
  const paneStats = document.getElementById("pane-stats");
  const chatMessages = document.getElementById("chat-messages");
  const formChat = document.getElementById("form-chat");
  const chatInput = document.getElementById("chat-input");
  const participantsList = document.getElementById("participants-list");
  const participantCount = document.getElementById("participant-count");

  // Network Telemetry Elements
  const statJitter = document.getElementById("stat-jitter");
  const statLoss = document.getElementById("stat-loss");
  const statPackets = document.getElementById("stat-packets");
  const statBytes = document.getElementById("stat-bytes");
  const statReplayed = document.getElementById("stat-replayed");
  const statAuthFails = document.getElementById("stat-auth-fails");

  // -------------------------------------------------------------
  // Bridge Initialization
  // -------------------------------------------------------------
  window.bridgeClient.on("status_change", ({ status, message }) => {
    statusText.textContent = message;
    if (status === "connected") {
      statusPill.className = "status-pill status-connected";
    } else {
      statusPill.className = "status-pill status-disconnected";
    }
  });

  // Automatically initiate connection to localhost bridge
  window.bridgeClient.connect();

  // -------------------------------------------------------------
  // View Routing Helpers
  // -------------------------------------------------------------
  function showView(targetId) {
    [viewAuth, viewDashboard, viewCall].forEach((v) => {
      if (v.id === targetId) {
        v.classList.add("active");
      } else {
        v.classList.remove("active");
      }
    });

    if (targetId === "view-call") {
      startCallTimer();
      updateGridDimensions();
    } else {
      stopCallTimer();
    }
  }

  function showNotification(msg, durationMs = 3500) {
    notificationText.textContent = msg;
    notificationBanner.classList.remove("hidden");
    setTimeout(() => {
      notificationBanner.classList.add("hidden");
    }, durationMs);
  }

  // -------------------------------------------------------------
  // VIEW 1: AUTHENTICATION HANDLERS
  // -------------------------------------------------------------
  tabBtnLogin.addEventListener("click", () => {
    tabBtnLogin.classList.add("active");
    tabBtnRegister.classList.remove("active");
    formLogin.classList.remove("hidden");
    formRegister.classList.add("hidden");
    authErrorMsg.classList.add("hidden");
  });

  tabBtnRegister.addEventListener("click", () => {
    tabBtnRegister.classList.add("active");
    tabBtnLogin.classList.remove("active");
    formRegister.classList.remove("hidden");
    formLogin.classList.add("hidden");
    authErrorMsg.classList.add("hidden");
  });

  // Login Form Submit
  formLogin.addEventListener("submit", async (e) => {
    e.preventDefault();
    authErrorMsg.classList.add("hidden");

    const username = document.getElementById("login-username").value.trim();
    const password = document.getElementById("login-password").value;
    const token = bridgeTokenInput.value.trim();

    if (token && token !== window.bridgeClient.bridgeToken) {
      window.bridgeClient.bridgeToken = token;
      window.bridgeClient.connect(token);
    }

    try {
      const resp = await window.bridgeClient.sendAction("login", { username, password });
      if (resp.success) {
        state.currentUser = {
          userId: resp.data.user_id,
          username: resp.data.username || username,
          numericId: resp.data.numeric_id,
        };
        profileUsername.textContent = state.currentUser.username;
        profileBadge.classList.remove("hidden");
        showView("view-dashboard");
      } else {
        authErrorMsg.textContent = resp.data.message || "Invalid username or password.";
        authErrorMsg.classList.remove("hidden");
      }
    } catch (err) {
      authErrorMsg.textContent = err.message || "Failed to communicate with media agent.";
      authErrorMsg.classList.remove("hidden");
    }
  });

  // Register Form Submit
  formRegister.addEventListener("submit", async (e) => {
    e.preventDefault();
    authErrorMsg.classList.add("hidden");

    const username = document.getElementById("reg-username").value.trim();
    const password = document.getElementById("reg-password").value;

    try {
      const resp = await window.bridgeClient.sendAction("register", { username, password });
      if (resp.success) {
        showNotification("Account created! Please sign in.");
        tabBtnLogin.click();
        document.getElementById("login-username").value = username;
      } else {
        authErrorMsg.textContent = resp.data.message || "Registration failed.";
        authErrorMsg.classList.remove("hidden");
      }
    } catch (err) {
      authErrorMsg.textContent = err.message;
      authErrorMsg.classList.remove("hidden");
    }
  });

  btnLogout.addEventListener("click", () => {
    state.currentUser = null;
    profileBadge.classList.add("hidden");
    showView("view-auth");
  });

  // -------------------------------------------------------------
  // VIEW 2: DASHBOARD HANDLERS
  // -------------------------------------------------------------
  formCreateRoom.addEventListener("submit", async (e) => {
    e.preventDefault();
    dashErrorMsg.classList.add("hidden");

    const title = document.getElementById("create-title").value.trim();
    const password = document.getElementById("create-password").value || null;

    try {
      const resp = await window.bridgeClient.sendAction("create_room", { title, password });
      if (resp.success) {
        const roomId = resp.data.room_id;
        // Automatically join the newly created room as host
        const joinResp = await window.bridgeClient.sendAction("join_room", { room_id: roomId, password });
        if (joinResp.success) {
          const participants = joinResp.data.room?.participants || [];
          enterMeetingRoom(roomId, title, true, participants);
        } else {
          dashErrorMsg.textContent = joinResp.data.message || "Failed to enter room.";
          dashErrorMsg.classList.remove("hidden");
        }
      } else {
        dashErrorMsg.textContent = resp.data.message || "Could not create room.";
        dashErrorMsg.classList.remove("hidden");
      }
    } catch (err) {
      dashErrorMsg.textContent = err.message;
      dashErrorMsg.classList.remove("hidden");
    }
  });

  formJoinRoom.addEventListener("submit", async (e) => {
    e.preventDefault();
    dashErrorMsg.classList.add("hidden");

    const roomId = document.getElementById("join-room-id").value.trim();
    const password = document.getElementById("join-password").value || null;

    try {
      const resp = await window.bridgeClient.sendAction("join_room", { room_id: roomId, password });
      if (resp.success) {
        const isHost = resp.data.participant?.is_host || false;
        const participants = resp.data.room?.participants || [];
        enterMeetingRoom(roomId, `Room ${roomId}`, isHost, participants);
      } else {
        dashErrorMsg.textContent = resp.data.message || "Failed to join room. Verify ID/Password.";
        dashErrorMsg.classList.remove("hidden");
      }
    } catch (err) {
      dashErrorMsg.textContent = err.message;
      dashErrorMsg.classList.remove("hidden");
    }
  });

  // -------------------------------------------------------------
  // VIEW 3: IN-CALL LOGIC & MEDIA RENDERING
  // -------------------------------------------------------------
  function enterMeetingRoom(roomId, title, isHost, participants = []) {
    state.currentRoom = { roomId, title, isHost };
    state.peers.clear();
    resetPeerTiles();

    callTitleDisplay.textContent = title;
    callRoomIdDisplay.textContent = roomId;

    if (isHost) {
      localHostTag.classList.remove("hidden");
      btnHostEndCall.classList.remove("hidden");
    } else {
      localHostTag.classList.add("hidden");
      btnHostEndCall.classList.add("hidden");
    }

    if (Array.isArray(participants)) {
      participants.forEach((p) => {
        const uid = p.user_id;
        const sid = p.numeric_id || uid;
        const selfUid = state.currentUser?.userId;
        const selfSid = state.currentUser?.numericId;
        if (uid !== selfUid && sid !== selfSid) {
          getOrAssignPeerSlot(sid, p.username || `User ${sid}`);
        }
      });
    }

    updateParticipantsListUI();
    showView("view-call");
    showNotification(`Connected to ${title}`);
    startBrowserCameraCapture();
  }

  btnCopyRoomId.addEventListener("click", () => {
    if (state.currentRoom) {
      navigator.clipboard.writeText(state.currentRoom.roomId);
      showNotification("Room ID copied to clipboard!");
    }
  });

  // Render Local Camera Preview Frame
  let browserCamStream = null;
  let browserCamTimer = null;
  let isBrowserCamActive = false;

  async function startBrowserCameraCapture() {
    stopBrowserCameraCapture();

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      console.log("[App] navigator.mediaDevices.getUserMedia not available on this origin (using agent video).");
      return;
    }

    try {
      // Prompt for camera access with constraints suitable for mobile and desktop
      browserCamStream = await navigator.mediaDevices.getUserMedia({
        video: {
          width: { ideal: 640 },
          height: { ideal: 480 },
          facingMode: "user",
        },
        audio: false,
      });

      const video = document.createElement("video");
      video.muted = true;
      video.playsInline = true;
      video.setAttribute("playsinline", "true");
      video.setAttribute("webkit-playsinline", "true");
      video.srcObject = browserCamStream;

      // Handle track unexpected ended (e.g. user revoked permission or camera switched)
      browserCamStream.getVideoTracks().forEach((track) => {
        track.onended = () => {
          console.warn("[App] Camera track ended; stopping browser camera capture.");
          stopBrowserCameraCapture();
        };
      });

      await video.play();

      const canvas = document.createElement("canvas");
      const ctx = canvas.getContext("2d");
      isBrowserCamActive = true;

      browserCamTimer = setInterval(() => {
        if (!isBrowserCamActive || state.isVideoMuted) return;
        if (video.videoWidth === 0 || video.videoHeight === 0) return;
        if (canvas.width !== video.videoWidth || canvas.height !== video.videoHeight) {
          canvas.width = video.videoWidth;
          canvas.height = video.videoHeight;
        }
        ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
        const dataUrl = canvas.toDataURL("image/jpeg", 0.6);
        renderBase64ToCanvas(dataUrl, localCanvas);
        localAvatar.classList.add("hidden");
        localCanvas.classList.remove("hidden");
        window.bridgeClient.sendAction("send_camera_frame", { frame_data: dataUrl });
      }, 100);
      console.log("[App] Live browser camera capture successfully active!");
    } catch (err) {
      console.warn("[App] Browser camera capture not active (falling back to agent video):", err.name, err.message);
      stopBrowserCameraCapture();
    }
  }

  function stopBrowserCameraCapture() {
    isBrowserCamActive = false;
    if (browserCamTimer) {
      clearInterval(browserCamTimer);
      browserCamTimer = null;
    }
    if (browserCamStream) {
      try {
        browserCamStream.getTracks().forEach((t) => t.stop());
      } catch (e) {
        // ignore
      }
      browserCamStream = null;
    }
    try {
      window.bridgeClient.sendAction("stop_browser_camera");
    } catch (e) {
      // ignore
    }
  }

  window.bridgeClient.on("local_video_frame", (base64Url) => {
    if (!state.isVideoMuted) {
      renderBase64ToCanvas(base64Url, localCanvas);
      localAvatar.classList.add("hidden");
      localCanvas.classList.remove("hidden");
    }
  });

  // Render Remote Participant Video / Screen Frame
  window.bridgeClient.on("remote_video_frame", ({ senderId, streamType, frameData }) => {
    let peerSlot = getOrAssignPeerSlot(senderId);
    if (!peerSlot) return; // Grid max capacity reached (4 users)

    renderBase64ToCanvas(frameData, peerSlot.canvas);
    if (peerSlot.avatar && !peerSlot.avatar.classList.contains("hidden")) {
      peerSlot.avatar.classList.add("hidden");
    }
    if (peerSlot.canvas && peerSlot.canvas.classList.contains("hidden")) {
      peerSlot.canvas.classList.remove("hidden");
    }
  });

  function renderBase64ToCanvas(base64Url, canvas) {
    if (!canvas || !base64Url) return;
    const img = new Image();
    img.onload = () => {
      const nw = img.naturalWidth || img.width;
      const nh = img.naturalHeight || img.height;
      if (nw && nh && (canvas.width !== nw || canvas.height !== nh)) {
        canvas.width = nw;
        canvas.height = nh;
      }
      const ctx = canvas.getContext("2d");
      if (ctx) {
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      }
    };
    img.onerror = (err) => {
      console.warn("[App] Error loading frame into canvas:", err);
    };
    img.src = base64Url;
  }

  function getOrAssignPeerSlot(senderId, name = null) {
    if (senderId === null || senderId === undefined) return null;
    const normId = String(senderId);

    // Check if peer is already assigned to a tile slot
    for (const slot of peerTiles) {
      if (slot.assignedId !== null && String(slot.assignedId) === normId) {
        if (name && (slot.name.textContent.startsWith("User ") || !slot.name.textContent)) {
          slot.name.textContent = name;
        }
        return slot;
      }
    }

    // Assign to first empty slot
    for (const slot of peerTiles) {
      if (slot.assignedId === null) {
        slot.assignedId = senderId;
        slot.tile.classList.remove("hidden");
        const displayName = name || `User ${normId.slice(-4)}`;
        slot.name.textContent = displayName;
        const initials = displayName.length >= 2 ? displayName.substring(0, 2).toUpperCase() : "U";
        const initialsEl = slot.avatar.querySelector(".avatar-initials");
        if (initialsEl) initialsEl.textContent = initials;
        slot.avatar.classList.remove("hidden");
        state.peers.set(normId, { name: displayName, isAudioMuted: false, isVideoMuted: false, rawId: senderId });
        updateGridDimensions();
        updateParticipantsListUI();
        return slot;
      }
    }
    return null;
  }

  function releasePeerSlot(senderId) {
    if (senderId === null || senderId === undefined) return;
    const normId = String(senderId);
    for (const slot of peerTiles) {
      if (slot.assignedId !== null && String(slot.assignedId) === normId) {
        slot.assignedId = null;
        slot.tile.classList.add("hidden");
        if (slot.canvas) {
          const ctx = slot.canvas.getContext("2d");
          ctx.clearRect(0, 0, slot.canvas.width, slot.canvas.height);
        }
        break;
      }
    }
    state.peers.delete(normId);
    updateGridDimensions();
    updateParticipantsListUI();
  }

  function resetPeerTiles() {
    peerTiles.forEach((slot) => {
      slot.assignedId = null;
      slot.tile.classList.add("hidden");
    });
  }

  function updateGridDimensions() {
    const totalTiles = 1 + Array.from(state.peers.keys()).length;
    videoGrid.className = `video-grid grid-${Math.min(4, totalTiles)}`;
  }

  // -------------------------------------------------------------
  // In-Call Controls (Mic, Cam, Screen, Leave)
  // -------------------------------------------------------------
  btnToggleMic.addEventListener("click", async () => {
    state.isAudioMuted = !state.isAudioMuted;
    try {
      await window.bridgeClient.sendAction("toggle_audio", { muted: state.isAudioMuted });
      if (state.isAudioMuted) {
        btnToggleMic.classList.add("active-danger");
        btnToggleMic.querySelector(".btn-label").textContent = "Unmute";
        localMicBadge.classList.add("muted");
      } else {
        btnToggleMic.classList.remove("active-danger");
        btnToggleMic.querySelector(".btn-label").textContent = "Mute";
        localMicBadge.classList.remove("muted");
      }
    } catch (e) {
      console.warn("Failed to toggle mic:", e);
    }
  });

  btnToggleCam.addEventListener("click", async () => {
    state.isVideoMuted = !state.isVideoMuted;
    try {
      await window.bridgeClient.sendAction("toggle_video", { muted: state.isVideoMuted });
      if (state.isVideoMuted) {
        btnToggleCam.classList.add("active-danger");
        btnToggleCam.querySelector(".btn-label").textContent = "Start Video";
        localCanvas.classList.add("hidden");
        localAvatar.classList.remove("hidden");
      } else {
        btnToggleCam.classList.remove("active-danger");
        btnToggleCam.querySelector(".btn-label").textContent = "Stop Video";
        localAvatar.classList.add("hidden");
        localCanvas.classList.remove("hidden");
      }
    } catch (e) {
      console.warn("Failed to toggle video:", e);
    }
  });

  btnToggleScreen.addEventListener("click", async () => {
    if (!state.isScreenSharing) {
      const ok = await window.screenShareManager.start(() => {
        // Callback if user terminates sharing via browser chrome
        state.isScreenSharing = false;
        btnToggleScreen.classList.remove("active-primary");
        btnToggleScreen.querySelector(".btn-label").textContent = "Share Screen";
      });
      if (ok) {
        state.isScreenSharing = true;
        btnToggleScreen.classList.add("active-primary");
        btnToggleScreen.querySelector(".btn-label").textContent = "Stop Sharing";
      }
    } else {
      window.screenShareManager.stop();
      state.isScreenSharing = false;
      btnToggleScreen.classList.remove("active-primary");
      btnToggleScreen.querySelector(".btn-label").textContent = "Share Screen";
    }
  });

  btnLeaveCall.addEventListener("click", async () => {
    if (confirm("Leave this meeting?")) {
      stopBrowserCameraCapture();
      window.screenShareManager.stop();
      await window.bridgeClient.sendAction("leave_room");
      showView("view-dashboard");
    }
  });

  btnHostEndCall.addEventListener("click", async () => {
    if (confirm("End meeting for all participants?")) {
      window.screenShareManager.stop();
      await window.bridgeClient.sendAction("host_end_room");
      showView("view-dashboard");
    }
  });

  // Call Duration Timer
  function startCallTimer() {
    state.callStartTime = Date.now();
    clearInterval(state.callTimerInterval);
    state.callTimerInterval = setInterval(() => {
      const elapsed = Math.floor((Date.now() - state.callStartTime) / 1000);
      const m = String(Math.floor(elapsed / 60)).padStart(2, "0");
      const s = String(elapsed % 60).padStart(2, "0");
      callTimer.textContent = `${m}:${s}`;
    }, 1000);
  }

  function stopCallTimer() {
    clearInterval(state.callTimerInterval);
    callTimer.textContent = "00:00";
  }

  // -------------------------------------------------------------
  // Sidebar (Chat, Participants, Network Telemetry)
  // -------------------------------------------------------------
  function toggleSidebar(paneId) {
    if (state.isSidebarOpen && document.getElementById(paneId).classList.contains("active")) {
      callSidebar.classList.add("hidden");
      state.isSidebarOpen = false;
    } else {
      callSidebar.classList.remove("hidden");
      state.isSidebarOpen = true;
      switchSidebarTab(paneId);
    }
  }

  function switchSidebarTab(paneId) {
    [paneChat, paneParticipants, paneStats].forEach((p) => p.classList.remove("active"));
    [sideTabChat, sideTabParticipants, sideTabStats].forEach((b) => b.classList.remove("active"));

    if (paneId === "pane-chat") {
      paneChat.classList.add("active");
      sideTabChat.classList.add("active");
      state.unreadChats = 0;
      chatBadge.classList.add("hidden");
    } else if (paneId === "pane-participants") {
      paneParticipants.classList.add("active");
      sideTabParticipants.classList.add("active");
    } else if (paneId === "pane-stats") {
      paneStats.classList.add("active");
      sideTabStats.classList.add("active");
    }
  }

  btnToggleChat.addEventListener("click", () => toggleSidebar("pane-chat"));
  btnToggleParticipants.addEventListener("click", () => toggleSidebar("pane-participants"));
  btnToggleStats.addEventListener("click", () => toggleSidebar("pane-stats"));
  btnCloseSidebar.addEventListener("click", () => {
    callSidebar.classList.add("hidden");
    state.isSidebarOpen = false;
  });

  sideTabChat.addEventListener("click", () => switchSidebarTab("pane-chat"));
  sideTabParticipants.addEventListener("click", () => switchSidebarTab("pane-participants"));
  sideTabStats.addEventListener("click", () => switchSidebarTab("pane-stats"));

  // Chat Submission
  formChat.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = chatInput.value.trim();
    if (!text) return;

    chatInput.value = "";
    appendChatMessage(state.currentUser?.username || "You", text, true);

    try {
      await window.bridgeClient.sendAction("send_chat", { text });
    } catch (err) {
      console.warn("Failed to send chat:", err);
    }
  });

  window.bridgeClient.on("chat_message", (payload) => {
    appendChatMessage(payload.username || "Peer", payload.text || "", false);
    if (!state.isSidebarOpen || !paneChat.classList.contains("active")) {
      state.unreadChats += 1;
      chatBadge.textContent = state.unreadChats;
      chatBadge.classList.remove("hidden");
    }
  });

  function appendChatMessage(author, text, isMine) {
    const bubble = document.createElement("div");
    bubble.className = `chat-bubble ${isMine ? "mine" : "peer"}`;

    if (!isMine) {
      const authorTag = document.createElement("div");
      authorTag.className = "chat-author";
      authorTag.textContent = author;
      bubble.appendChild(authorTag);
    }

    const textSpan = document.createElement("span");
    textSpan.textContent = text;
    bubble.appendChild(textSpan);

    chatMessages.appendChild(bubble);
    chatMessages.scrollTop = chatMessages.scrollHeight;
  }

  // Participants Tab UI Update
  function updateParticipantsListUI() {
    participantsList.innerHTML = "";
    participantCount.textContent = 1 + state.peers.size;

    // Self
    const selfItem = document.createElement("li");
    selfItem.className = "participant-item";
    selfItem.innerHTML = `
      <div class="p-info">
        <span>${state.currentUser?.username || "You"} (You)</span>
        ${state.currentRoom?.isHost ? '<span class="host-pill">HOST</span>' : ""}
      </div>
      <span>&#127908;</span>
    `;
    participantsList.appendChild(selfItem);

    // Peers
    state.peers.forEach((peer, senderId) => {
      const item = document.createElement("li");
      item.className = "participant-item";

      let kickBtn = "";
      if (state.currentRoom?.isHost) {
        kickBtn = `<button class="btn-kick" data-id="${senderId}">Kick</button>`;
      }

      item.innerHTML = `
        <div class="p-info">
          <span>${peer.name}</span>
        </div>
        <div>
          ${kickBtn}
        </div>
      `;

      if (state.currentRoom?.isHost) {
        const btn = item.querySelector(".btn-kick");
        btn.addEventListener("click", async () => {
          if (confirm(`Remove ${peer.name}?`)) {
            await window.bridgeClient.sendAction("host_kick", { target_user_id: senderId });
          }
        });
      }

      participantsList.appendChild(item);
    });
  }

  // -------------------------------------------------------------
  // Real-Time Network Telemetry Display
  // -------------------------------------------------------------
  window.bridgeClient.on("stats_update", (stats) => {
    if (!stats || !stats.active) return;

    statLoss.textContent = stats.total_packets_received ? String(stats.total_replayed_dropped) : "0";
    statPackets.textContent = String(stats.total_packets_received);
    statBytes.textContent = `${Math.round(stats.total_bytes_received / 1024)} KB`;
    statReplayed.textContent = String(stats.total_replayed_dropped);
    statAuthFails.textContent = String(stats.total_auth_failed_dropped);

    // Compute average jitter across streams
    const streamKeys = Object.keys(stats.streams || {});
    if (streamKeys.length > 0) {
      let sumJitter = 0;
      streamKeys.forEach((k) => {
        sumJitter += stats.streams[k].jitter_ms || 0;
      });
      statJitter.textContent = `${(sumJitter / streamKeys.length).toFixed(1)} ms`;
    }
  });

  // -------------------------------------------------------------
  // Peer Join / Leave / Kick Notifications
  // -------------------------------------------------------------
  window.bridgeClient.on("participant_joined", (payload) => {
    const p = payload.participant || payload;
    const username = p.username || "New participant";
    const sid = p.numeric_id || p.user_id;
    const selfUid = state.currentUser?.userId;
    const selfSid = state.currentUser?.numericId;
    if (sid && sid !== selfUid && sid !== selfSid) {
      getOrAssignPeerSlot(sid, username);
    }
    showNotification(`${username} joined the room.`);
    updateParticipantsListUI();
  });

  window.bridgeClient.on("room_state", (payload) => {
    const participants = payload.participants || [];
    participants.forEach((p) => {
      const uid = p.user_id;
      const sid = p.numeric_id || uid;
      const selfUid = state.currentUser?.userId;
      const selfSid = state.currentUser?.numericId;
      if (uid !== selfUid && sid !== selfSid) {
        getOrAssignPeerSlot(sid, p.username || `User ${sid}`);
      }
    });
    updateParticipantsListUI();
  });

  window.bridgeClient.on("participant_left", (payload) => {
    const sid = payload.numeric_id || payload.sender_id || payload.user_id;
    if (sid) {
      releasePeerSlot(sid);
    }
    showNotification(`${payload.username || "A participant"} left the room.`);
  });

  window.bridgeClient.on("kicked", (msg) => {
    alert(msg || "You were removed from the room by the host.");
    window.screenShareManager.stop();
    showView("view-dashboard");
  });

  window.bridgeClient.on("room_ended", (msg) => {
    alert(msg || "The host ended the meeting.");
    window.screenShareManager.stop();
    showView("view-dashboard");
  });
});
