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
    pendingRequests: [],      // waiting-room candidates when host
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
  const btnOpenAuth = document.getElementById("btn-open-auth");
  const btnLogout = document.getElementById("btn-logout");
  const notificationBanner = document.getElementById("notification-banner");
  const notificationText = document.getElementById("notification-text");
  let notificationTimer;

  // Views
  const viewAuth = document.getElementById("view-auth");
  const viewDashboard = document.getElementById("view-dashboard");
  const viewPreview = document.getElementById("view-preview");
  const viewCall = document.getElementById("view-call");

  // Auth Elements
  const tabBtnLogin = document.getElementById("tab-btn-login");
  const tabBtnRegister = document.getElementById("tab-btn-register");
  const authBack = document.getElementById("btn-auth-back");
  const authHeading = document.getElementById("auth-heading");
  const authContext = document.getElementById("auth-context");
  const formLogin = document.getElementById("form-login");
  const formRegister = document.getElementById("form-register");
  const authErrorMsg = document.getElementById("auth-error-msg");
  const bridgeTokenInput = document.getElementById("bridge-token-input");

  // Dashboard Elements
  const formCreateRoom = document.getElementById("form-create-room");
  const createTitleInput = document.getElementById("create-title");
  const createRoomIdInput = document.getElementById("create-room-id");
  const createPasswordInput = document.getElementById("create-password");
  const createMaxParticipantsSelect = document.getElementById("create-max-participants");
  const createRequireApproval = document.getElementById("create-require-approval");
  const createAllowHostControls = document.getElementById("create-allow-host-controls");
  const btnCreateCopyInvite = document.getElementById("btn-create-copy-invite");
  const createErrorMsg = document.getElementById("create-error-msg");
  const meetingHomeHeading = document.getElementById("meeting-home-heading");
  const formJoinRoom = document.getElementById("form-join-room");
  const joinCodeInput = document.getElementById("join-room-id");
  const dashErrorMsg = document.getElementById("dash-error-msg");

  const devicePreview = new MeetingDevicePreview();
  const previewHeading = document.getElementById("preview-heading");
  const previewRoomName = document.getElementById("preview-room-name");
  const previewRoomMeta = document.getElementById("preview-room-meta");
  const previewRoomCode = document.getElementById("preview-room-code");
  const btnPreviewCopyInvite = document.getElementById("btn-preview-copy-invite");
  const previewRoomSummary = document.getElementById("preview-room-summary");
  const previewInitial = document.getElementById("preview-initial");
  const previewBack = document.getElementById("btn-preview-back");
  const formEnterMeeting = document.getElementById("form-enter-meeting");
  const btnEnterMeeting = document.getElementById("btn-enter-meeting");
  const joinPasswordGroup = document.getElementById("join-password-group");
  const joinPasswordInput = document.getElementById("join-password");
  const previewError = document.getElementById("preview-error");
  const waitingApprovalBox = document.getElementById("waiting-approval-box");
  const waitingApprovalText = document.getElementById("waiting-approval-text");
  const btnCancelWait = document.getElementById("btn-cancel-wait");
  let pendingMeeting = null;
  let isWaitingApproval = false;

  // Call Header Elements
  const callTitleDisplay = document.getElementById("call-title-display");
  const callRoomIdDisplay = document.getElementById("call-room-id-display");
  const callCapacityDisplay = document.getElementById("call-capacity-display");
  const btnCopyInvite = document.getElementById("btn-copy-invite");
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
  const pendingBadge = document.getElementById("pending-badge");
  const approvalToast = document.getElementById("approval-toast");
  const approvalToastName = document.getElementById("approval-toast-name");
  const btnToastAdmit = document.getElementById("btn-toast-admit");
  const btnToastDecline = document.getElementById("btn-toast-decline");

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
  const pendingApprovalsSection = document.getElementById("pending-approvals-section");
  const pendingApprovalsList = document.getElementById("pending-approvals-list");
  const pendingCount = document.getElementById("pending-count");
  const participantsList = document.getElementById("participants-list");
  const participantCount = document.getElementById("participant-count");
  const participantCapacity = document.getElementById("participant-capacity");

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
    if (status === "disconnected" && state.currentUser) {
      returnToSignIn("Media agent disconnected. Sign in again");
    }
  });
  window.bridgeClient.on("session_replaced", () => {
    if (state.currentUser) returnToSignIn("Media agent signed in from another tab");
  });

  // Automatically initiate connection to localhost bridge
  window.bridgeClient.connect();

  // -------------------------------------------------------------
  // View Routing Helpers
  // -------------------------------------------------------------
  function showView(targetId) {
    if (targetId !== "view-preview" && viewPreview.classList.contains("active")) {
      cancelPendingJoinIfAny();
      devicePreview.stop("video");
      devicePreview.stop("audio");
      pendingMeeting = null;
      joinPasswordInput.value = "";
    }
    if (targetId !== "view-call" && viewCall.classList.contains("active")) {
      stopBrowserCameraCapture();
      window.browserAudio?.stopCapture();
      window.browserAudio?.resetPlayback();
      window.screenShareManager.stop();
      state.currentRoom = null;
      state.peers.clear();
      state.pendingRequests = [];
      updatePendingApprovalsUI();
      resetPeerTiles();
      closeSidebar();
    }
    [viewAuth, viewDashboard, viewPreview, viewCall].forEach((v) => {
      if (v.id === targetId) {
        v.classList.add("active");
      } else {
        v.classList.remove("active");
      }
    });
    btnOpenAuth.classList.toggle("hidden", targetId !== "view-dashboard" || Boolean(state.currentUser));

    if (targetId === "view-call") {
      startCallTimer();
      updateGridDimensions();
    } else {
      stopCallTimer();
    }
  }

  function showNotification(msg, durationMs = 3500) {
    clearTimeout(notificationTimer);
    notificationText.textContent = msg;
    notificationBanner.classList.remove("hidden");
    notificationTimer = setTimeout(() => {
      notificationBanner.classList.add("hidden");
    }, durationMs);
  }

  // -------------------------------------------------------------
  // VIEW 1: AUTHENTICATION HANDLERS
  // -------------------------------------------------------------
  function openAuth(meeting = null) {
    authContext.textContent = meeting
      ? (meeting.create ? "Sign in to start your meeting" : "Sign in to open the device preview")
      : "Use your account to create or join a meeting";
    tabBtnLogin.click();
    showView("view-auth");
    pendingMeeting = meeting;
    authHeading.focus();
  }

  function continueToMeeting(meeting) {
    if (state.currentUser) openMeetingPreview(meeting);
    else openAuth(meeting);
  }

  btnOpenAuth.addEventListener("click", () => openAuth());
  authBack.addEventListener("click", () => {
    pendingMeeting = null;
    clearInviteFromAddress();
    showView("view-dashboard");
    meetingHomeHeading.focus();
  });

  tabBtnLogin.addEventListener("click", () => {
    authHeading.textContent = "Sign in to CNSAAT";
    tabBtnLogin.setAttribute("aria-pressed", "true");
    tabBtnRegister.setAttribute("aria-pressed", "false");
    tabBtnLogin.classList.add("active");
    tabBtnRegister.classList.remove("active");
    formLogin.classList.remove("hidden");
    formRegister.classList.add("hidden");
    authErrorMsg.classList.add("hidden");
  });

  tabBtnRegister.addEventListener("click", () => {
    authHeading.textContent = "Create your account";
    tabBtnLogin.setAttribute("aria-pressed", "false");
    tabBtnRegister.setAttribute("aria-pressed", "true");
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
          browserSessionBound: resp.data.browser_session_bound === true,
        };
        profileUsername.textContent = state.currentUser.username;
        profileBadge.classList.remove("hidden");
        notificationBanner.classList.add("hidden");
        if (pendingMeeting) {
          openMeetingPreview(pendingMeeting);
        } else {
          showView("view-dashboard");
          meetingHomeHeading.focus();
        }
      } else {
        authErrorMsg.textContent = resp.data?.reason || resp.data?.message || "Invalid username or password";
        authErrorMsg.classList.remove("hidden");
      }
    } catch (err) {
      authErrorMsg.textContent = err.message || "Could not reach media agent";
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
        showNotification("Account created. Sign in to continue");
        tabBtnLogin.click();
        document.getElementById("login-username").value = username;
      } else {
        authErrorMsg.textContent = resp.data?.reason || resp.data?.message || "Registration failed";
        authErrorMsg.classList.remove("hidden");
      }
    } catch (err) {
      authErrorMsg.textContent = err.message;
      authErrorMsg.classList.remove("hidden");
    }
  });

  btnLogout.addEventListener("click", async () => {
    try {
      if (state.currentUser?.browserSessionBound) await sendCallAction("logout");
      else if (state.currentRoom) await sendCallAction("leave_room");
    } catch (error) {
      showNotification(error.message);
      return;
    }
    state.currentUser = null;
    profileBadge.classList.add("hidden");
    showView("view-dashboard");
    meetingHomeHeading.focus();
  });

  function returnToSignIn(message) {
    const meeting = pendingMeeting;
    state.currentUser = null;
    profileBadge.classList.add("hidden");
    openAuth(meeting);
    authErrorMsg.textContent = message;
    authErrorMsg.classList.remove("hidden");
  }

  // -------------------------------------------------------------
  // Meeting dashboard and pre-call lobby
  // -------------------------------------------------------------
  function isMeetingCode(value) {
    return /^[a-z0-9_-]{1,64}$/i.test(value);
  }

  function generateMeetingCode() {
    if (window.crypto?.getRandomValues) {
      const bytes = new Uint8Array(4);
      window.crypto.getRandomValues(bytes);
      const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
      return `room-${hex}`;
    }
    return `room-${Math.random().toString(16).slice(2, 10).padEnd(8, "0")}`;
  }

  function buildInviteUrl(roomId) {
    const link = new URL(location.pathname, location.origin);
    link.searchParams.set("room", roomId);
    return link.href;
  }

  async function copyInviteLink(roomId) {
    if (!roomId) return;
    try {
      await navigator.clipboard.writeText(buildInviteUrl(roomId));
      showNotification(`Invite link copied (${roomId})`);
    } catch {
      showNotification(`Copy failed — share code ${roomId}`);
    }
  }

  function populateCreateDefaults() {
    if (createRoomIdInput) createRoomIdInput.value = generateMeetingCode();
    if (createMaxParticipantsSelect) createMaxParticipantsSelect.value = "4";
    if (createAllowHostControls) createAllowHostControls.checked = true;
    createErrorMsg?.classList.add("hidden");
  }

  function resetRoomForms() {
    formCreateRoom.reset();
    formJoinRoom.reset();
    populateCreateDefaults();
  }

  populateCreateDefaults();

  btnCreateCopyInvite?.addEventListener("click", () => {
    const rawCode = createRoomIdInput?.value.trim() || "";
    if (rawCode && !isMeetingCode(rawCode)) {
      createErrorMsg.textContent = "Meeting code can only use letters, numbers, hyphens, or underscores";
      createErrorMsg.classList.remove("hidden");
      createRoomIdInput.focus();
      return;
    }
    const code = rawCode || generateMeetingCode();
    if (createRoomIdInput && !createRoomIdInput.value.trim()) {
      createRoomIdInput.value = code;
    }
    createErrorMsg?.classList.add("hidden");
    copyInviteLink(code);
  });

  btnPreviewCopyInvite?.addEventListener("click", () => {
    const code = pendingMeeting?.roomId || previewRoomCode?.textContent?.trim();
    if (code && code !== "-") copyInviteLink(code);
  });

  formCreateRoom.addEventListener("submit", (e) => {
    e.preventDefault();
    createErrorMsg?.classList.add("hidden");
    const title = createTitleInput.value.trim() || "New meeting";
    const roomId = createRoomIdInput?.value.trim() || generateMeetingCode();
    if (!isMeetingCode(roomId)) {
      createErrorMsg.textContent = "Meeting code can only use letters, numbers, hyphens, or underscores";
      createErrorMsg.classList.remove("hidden");
      createRoomIdInput.focus();
      return;
    }
    const password = createPasswordInput.value || null;
    const maxParticipants = parseInt(createMaxParticipantsSelect?.value || "4", 10) || 4;
    const requireApproval = Boolean(createRequireApproval?.checked);
    const allowHostControls = createAllowHostControls ? Boolean(createAllowHostControls.checked) : true;
    continueToMeeting({
      title,
      roomId,
      password,
      maxParticipants,
      requireApproval,
      allowHostControls,
      create: true,
    });
  });

  const invitedRoom = new URL(location.href).searchParams.get("room")?.trim();
  if (invitedRoom && isMeetingCode(invitedRoom)) {
    joinCodeInput.value = invitedRoom;
    openAuth({ roomId: invitedRoom });
  }

  formJoinRoom.addEventListener("submit", (e) => {
    e.preventDefault();
    const input = joinCodeInput.value.trim();
    let roomId = input;
    if (!isMeetingCode(input)) {
      try {
        const invite = new URL(input);
        roomId = /^https?:$/.test(invite.protocol) ? invite.searchParams.get("room")?.trim() : null;
      } catch {
        roomId = null;
      }
    }
    if (!roomId || !isMeetingCode(roomId)) {
      dashErrorMsg.textContent = "Enter a meeting code or invite link";
      dashErrorMsg.classList.remove("hidden");
      joinCodeInput.focus();
      return;
    }
    continueToMeeting({ roomId });
  });

  function setWaitingApproval(waiting, message = "Waiting for host approval") {
    isWaitingApproval = waiting;
    waitingApprovalBox.classList.toggle("hidden", !waiting);
    waitingApprovalText.textContent = message;
    btnEnterMeeting.classList.toggle("hidden", waiting);
    btnEnterMeeting.disabled = waiting;
    btnLogout.disabled = waiting;
  }

  function cancelPendingJoinIfAny() {
    if (!isWaitingApproval) return;
    const roomId = pendingMeeting?.roomId;
    setWaitingApproval(false);
    if (roomId) {
      window.bridgeClient.sendAction("cancel_join_request", { room_id: roomId }).catch(() => {});
    }
  }

  function openMeetingPreview(meeting) {
    pendingMeeting = meeting;
    setWaitingApproval(false);
    createErrorMsg?.classList.add("hidden");
    dashErrorMsg.classList.add("hidden");
    previewError.classList.add("hidden");
    joinPasswordGroup.classList.add("hidden");
    joinPasswordInput.disabled = true;
    joinPasswordInput.required = false;
    previewHeading.textContent = meeting.create ? "Ready to start?" : "Ready to join?";
    previewRoomName.textContent = meeting.title || `Meeting code ${meeting.roomId}`;
    if (previewRoomMeta && previewRoomCode) {
      previewRoomCode.textContent = meeting.roomId || "-";
      previewRoomMeta.classList.toggle("hidden", !meeting.roomId);
    }
    if (previewRoomSummary) {
      if (meeting.create) {
        const cap = meeting.maxParticipants || 4;
        const access = meeting.requireApproval ? "Host approval" : "Open join";
        const pw = meeting.password ? "Password set" : "No password";
        const controls = meeting.allowHostControls !== false ? "Host controls on" : "Host controls off";
        previewRoomSummary.textContent = `Max ${cap} · ${pw} · ${access} · ${controls}`;
        previewRoomSummary.classList.remove("hidden");
      } else {
        previewRoomSummary.classList.add("hidden");
      }
    }
    previewInitial.textContent = state.currentUser.username.slice(0, 1).toUpperCase();
    btnEnterMeeting.textContent = meeting.create ? "Start call" : "Join now";
    showView("view-preview");
    previewHeading.focus();
  }

  btnCancelWait.addEventListener("click", () => {
    cancelPendingJoinIfAny();
    btnEnterMeeting.textContent = pendingMeeting?.create ? "Start call" : "Join now";
    btnEnterMeeting.disabled = previewBack.disabled = btnLogout.disabled = false;
    btnEnterMeeting.focus();
  });

  function clearInviteFromAddress() {
    const address = new URL(location.href);
    if (address.searchParams.has("room")) {
      address.searchParams.delete("room");
      history.replaceState(null, "", address);
    }
  }

  previewBack.addEventListener("click", () => {
    clearInviteFromAddress();
    const returnFocus = pendingMeeting.create ? formCreateRoom.querySelector("button") : joinCodeInput;
    showView("view-dashboard");
    returnFocus.focus();
  });

  const joinErrors = {
    INVALID_PASSWORD: "Enter the room password and try again",
    ROOM_NOT_FOUND: "Meeting not found — check the code or ask for a new link",
    ROOM_FULL: "Meeting is at capacity",
  };
  formEnterMeeting.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!pendingMeeting || btnEnterMeeting.disabled) return;
    const meeting = pendingMeeting;
    previewError.classList.add("hidden");
    btnEnterMeeting.disabled = previewBack.disabled = btnLogout.disabled = true;
    btnEnterMeeting.textContent = meeting.create ? "Starting…" : "Joining…";
    devicePreview.setBusy(true);
    let needsPassword = false;
    let restartMicPreview = false;
    try {
      if (meeting.create) {
        const result = await window.bridgeClient.sendAction("create_room", {
          title: meeting.title,
          room_id: meeting.roomId || null,
          password: meeting.password,
          max_participants: meeting.maxParticipants || 4,
          require_approval: Boolean(meeting.requireApproval),
          allow_host_controls: meeting.allowHostControls !== false,
        });
        if (!result.success) throw new Error(result.data?.reason || "Could not create meeting");
        meeting.roomId = result.data.room_id;
        meeting.create = false;
      }
      const audioMuted = !devicePreview.isEnabled("audio");
      const videoMuted = !devicePreview.isEnabled("video");
      // Let the media agent open the microphone after the browser test releases it.
      devicePreview.stop("audio");
      restartMicPreview = !audioMuted;
      const result = await window.bridgeClient.sendAction("join_room", {
        room_id: meeting.roomId,
        password: meeting.password || joinPasswordInput.value || null,
        audio_muted: audioMuted,
        video_muted: videoMuted,
      });
      if (!result.success) {
        const reason = result.data?.reason;
        needsPassword = reason === "INVALID_PASSWORD";
        throw new Error(joinErrors[reason] || result.data?.message || "Could not join meeting");
      }

      if (result.data?.status === "WAITING_APPROVAL") {
        state.isAudioMuted = audioMuted;
        state.isVideoMuted = videoMuted;
        restartMicPreview = false;
        setWaitingApproval(true, "Waiting for host approval");
        return;
      }

      const room = result.data.room;
      const cameraStream = videoMuted ? undefined : devicePreview.takeCamera();
      state.isAudioMuted = audioMuted;
      state.isVideoMuted = videoMuted;
      resetRoomForms();
      clearInviteFromAddress();
      if (result.data.participant?.numeric_id != null) {
        state.currentUser.numericId = result.data.participant.numeric_id;
      }
      enterMeetingRoom(
        meeting.roomId, room?.title || meeting.title || "Meeting",
        result.data.participant?.is_host || false, room?.participants || [], cameraStream,
        result.data.pending_requests || [], room || {}
      );
      restartMicPreview = false;
    } catch (error) {
      previewError.textContent = error.message;
      previewError.classList.remove("hidden");
      if (needsPassword) {
        joinPasswordGroup.classList.remove("hidden");
        joinPasswordInput.disabled = false;
        joinPasswordInput.required = true;
        joinPasswordInput.focus();
      }
    } finally {
      devicePreview.setBusy(false);
      if (restartMicPreview) devicePreview.toggle("audio");
      if (!isWaitingApproval) {
        btnEnterMeeting.textContent = meeting.create ? "Start call" : "Join now";
        btnEnterMeeting.disabled = previewBack.disabled = btnLogout.disabled = false;
      } else {
        previewBack.disabled = false;
      }
    }
  });

  // -------------------------------------------------------------
  // VIEW 3: IN-CALL LOGIC & MEDIA RENDERING
  // -------------------------------------------------------------
  function enterMeetingRoom(
    roomId, title, isHost, participants, cameraStream, pendingRequests = [], roomMeta = {}
  ) {
    const maxParticipants = Number(roomMeta?.max_participants) || 4;
    const allowHostControls = roomMeta?.allow_host_controls !== false;
    state.currentRoom = { roomId, title, isHost, maxParticipants, allowHostControls };
    state.peers.clear();
    state.pendingRequests = Array.isArray(pendingRequests) ? pendingRequests : [];
    resetPeerTiles();

    callTitleDisplay.textContent = title;
    callRoomIdDisplay.textContent = roomId;
    if (callCapacityDisplay) callCapacityDisplay.textContent = `Max ${maxParticipants}`;
    if (participantCapacity) participantCapacity.textContent = `/${maxParticipants}`;
    document.getElementById("call-local-initials").textContent = state.currentUser.username.slice(0, 2).toUpperCase();
    localCanvas.classList.add("hidden");
    localAvatar.classList.remove("hidden");
    closeSidebar();
    state.unreadChats = 0;
    chatBadge.classList.add("hidden");
    chatMessages.querySelectorAll(".chat-bubble").forEach((message) => message.remove());
    resetScreenShareButton();

    localHostTag.classList.toggle("hidden", !isHost);
    btnHostEndCall.classList.toggle("hidden", !(isHost && allowHostControls));

    if (Array.isArray(participants)) {
      participants.forEach((p) => {
        const uid = p.user_id;
        const sid = p.numeric_id || uid;
        const selfUid = state.currentUser?.userId;
        const selfSid = state.currentUser?.numericId;
        if (uid !== selfUid && sid !== selfSid) {
          updatePeerMedia(sid, p);
        }
      });
    }

    updateParticipantsListUI();
    updatePendingApprovalsUI();
    updateMediaControls();
    showView("view-call");
    callTitleDisplay.focus();
    showNotification(`Connected to ${title}`);
    if (!state.isVideoMuted) startBrowserCameraCapture(cameraStream);
    if (window.bridgeClient.gatewayMode === "browser_gateway") {
      window.browserAudio?.ensurePlaybackContext();
      if (!state.isAudioMuted) window.browserAudio?.startCapture();
    }
  }

  btnCopyInvite.addEventListener("click", () => {
    if (!state.currentRoom) return;
    copyInviteLink(state.currentRoom.roomId);
  });

  // Render Local Camera Preview Frame
  let browserCamStream = null;
  let browserCamTimer = null;
  let cameraRequest = null;

  async function startBrowserCameraCapture(previewStream) {
    stopBrowserCameraCapture(false);
    const currentRequest = Symbol();
    cameraRequest = currentRequest;
    try {
      const stream = previewStream || await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" },
      });
      if (cameraRequest !== currentRequest) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      browserCamStream = stream;

      const video = document.createElement("video");
      video.muted = true;
      video.playsInline = true;
      video.srcObject = stream;
      stream.getVideoTracks().forEach((track) => {
        track.addEventListener("ended", () => {
          if (browserCamStream === stream) stopBrowserCameraCapture();
        });
      });

      await video.play();
      if (cameraRequest !== currentRequest) return;

      const canvas = document.createElement("canvas");
      const ctx = canvas.getContext("2d");

      const isCloudGateway = window.bridgeClient.gatewayMode === "browser_gateway";
      const captureIntervalMs = isCloudGateway ? 125 : 100;
      const jpegQuality = isCloudGateway ? 0.55 : 0.6;

      browserCamTimer = setInterval(() => {
        if (state.isVideoMuted) return;
        if (video.videoWidth === 0 || video.videoHeight === 0) return;
        const maxWidth = isCloudGateway ? 480 : video.videoWidth;
        const scale = Math.min(1, maxWidth / video.videoWidth);
        const targetW = Math.max(1, Math.round(video.videoWidth * scale));
        const targetH = Math.max(1, Math.round(video.videoHeight * scale));
        if (canvas.width !== targetW || canvas.height !== targetH) {
          canvas.width = targetW;
          canvas.height = targetH;
        }
        ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
        const dataUrl = canvas.toDataURL("image/jpeg", jpegQuality);
        renderBase64ToCanvas(dataUrl, localCanvas);
        localAvatar.classList.add("hidden");
        localCanvas.classList.remove("hidden");
        window.bridgeClient.sendMediaEvent("send_camera_frame", { frame_data: dataUrl });
      }, captureIntervalMs);
    } catch (err) {
      if (cameraRequest === currentRequest) {
        console.warn("[App] Using agent video:", err.message);
        stopBrowserCameraCapture();
      }
    }
  }

  function stopBrowserCameraCapture(notifyAgent = true) {
    const wasActive = Boolean(browserCamStream || browserCamTimer);
    cameraRequest = null;
    clearInterval(browserCamTimer);
    browserCamTimer = null;
    browserCamStream?.getTracks().forEach((track) => track.stop());
    browserCamStream = null;
    if (notifyAgent && wasActive) {
      window.bridgeClient.sendMediaEvent("stop_browser_camera");
    }
  }

  window.bridgeClient.on("local_video_frame", (base64Url) => {
    if (state.currentRoom && !state.isVideoMuted) {
      renderBase64ToCanvas(base64Url, localCanvas);
      localAvatar.classList.add("hidden");
      localCanvas.classList.remove("hidden");
    }
  });

  // Render Remote Participant Video / Screen Frame
  window.bridgeClient.on("remote_video_frame", ({ senderId, streamType, frameData }) => {
    if (!state.currentRoom || String(senderId) === String(state.currentUser?.numericId)) return;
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

  window.bridgeClient.on("remote_audio_frame", ({ senderId, sampleRate, audioData }) => {
    if (!state.currentRoom || String(senderId) === String(state.currentUser?.numericId)) return;
    window.browserAudio?.playRemoteAudio(senderId, sampleRate, audioData);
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

  function getOrAssignPeerSlot(senderId, name = null, userId = null, isHost = false) {
    if (senderId === null || senderId === undefined) return null;
    const normId = String(senderId);

    // Check if peer is already assigned to a tile slot
    for (const slot of peerTiles) {
      if (slot.assignedId !== null && String(slot.assignedId) === normId) {
        const existingPeer = state.peers.get(normId);
        if (name && (slot.name.textContent.startsWith("User ") || !slot.name.textContent || slot.name.textContent !== name)) {
          slot.name.textContent = name;
          const initialsEl = slot.avatar.querySelector(".avatar-initials");
          if (initialsEl) {
            initialsEl.textContent = name.length >= 2 ? name.substring(0, 2).toUpperCase() : "U";
          }
          if (existingPeer) existingPeer.name = name;
        }
        if (existingPeer) {
          if (userId) existingPeer.userId = userId;
          if (isHost) existingPeer.isHost = true;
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
        slot.canvas.classList.add("hidden");
        setMicBadge(slot.mic, false);
        state.peers.set(normId, {
          name: displayName,
          userId: userId || null,
          isHost: Boolean(isHost),
          isAudioMuted: false,
          isVideoMuted: false,
          rawId: senderId,
        });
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

  function updatePeerMedia(senderId, participant) {
    const slot = getOrAssignPeerSlot(
      senderId,
      participant.username,
      participant.user_id || null,
      Boolean(participant.is_host)
    );
    if (!slot) return;
    const peer = state.peers.get(String(senderId));
    if (peer) {
      if ("audio_muted" in participant) peer.isAudioMuted = Boolean(participant.audio_muted);
      if ("video_muted" in participant) peer.isVideoMuted = Boolean(participant.video_muted);
      if ("is_host" in participant) peer.isHost = Boolean(participant.is_host);
      if (participant.user_id) peer.userId = participant.user_id;
    }
    setMicBadge(slot.mic, Boolean(participant.audio_muted));
    if (participant.video_muted) {
      slot.canvas.classList.add("hidden");
      slot.avatar.classList.remove("hidden");
    }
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
  function setMicBadge(badge, muted) {
    badge.classList.toggle("muted", muted);
    badge.setAttribute("aria-label", muted ? "Microphone muted" : "Microphone on");
  }

  async function sendCallAction(action, data) {
    const response = await window.bridgeClient.sendAction(action, data);
    if (response.success === false) {
      throw new Error(response.data?.message || "The media agent could not complete the action.");
    }
    return response;
  }

  function updateMediaControls() {
    btnToggleMic.classList.toggle("active-danger", state.isAudioMuted);
    btnToggleMic.querySelector(".btn-label").textContent = state.isAudioMuted ? "Unmute" : "Mute";
    setMicBadge(localMicBadge, state.isAudioMuted);
    btnToggleCam.classList.toggle("active-danger", state.isVideoMuted);
    btnToggleCam.querySelector(".btn-label").textContent = state.isVideoMuted ? "Start video" : "Stop video";
    if (state.isVideoMuted) {
      localCanvas.classList.add("hidden");
      localAvatar.classList.remove("hidden");
    }
  }

  async function toggleCallMedia(button, action, key) {
    button.disabled = true;
    try {
      const muted = !state[key];
      await sendCallAction(action, { muted });
      state[key] = muted;
      if (action === "toggle_video" && state.currentRoom) {
        if (muted) stopBrowserCameraCapture();
        else startBrowserCameraCapture();
      }
      if (action === "toggle_audio" && state.currentRoom && window.bridgeClient.gatewayMode === "browser_gateway") {
        if (muted) window.browserAudio?.stopCapture();
        else window.browserAudio?.startCapture();
      }
      updateMediaControls();
    } catch (e) {
      showNotification(e.message);
    } finally {
      button.disabled = false;
    }
  }

  btnToggleMic.addEventListener("click", () => toggleCallMedia(btnToggleMic, "toggle_audio", "isAudioMuted"));
  btnToggleCam.addEventListener("click", () => toggleCallMedia(btnToggleCam, "toggle_video", "isVideoMuted"));

  function resetScreenShareButton() {
    state.isScreenSharing = false;
    btnToggleScreen.classList.remove("active-primary");
    btnToggleScreen.querySelector(".btn-label").textContent = "Share screen";
  }

  btnToggleScreen.addEventListener("click", async () => {
    if (!state.isScreenSharing) {
      const ok = await window.screenShareManager.start(resetScreenShareButton);
      if (ok) {
        state.isScreenSharing = true;
        btnToggleScreen.classList.add("active-primary");
        btnToggleScreen.querySelector(".btn-label").textContent = "Stop sharing";
      }
    } else {
      window.screenShareManager.stop();
      resetScreenShareButton();
    }
  });

  btnLeaveCall.addEventListener("click", async () => {
    if (confirm("Leave this meeting?")) {
      try {
        await sendCallAction("leave_room");
        showView("view-dashboard");
      } catch (error) {
        showNotification(error.message);
      }
    }
  });

  btnHostEndCall.addEventListener("click", async () => {
    if (confirm("End meeting for all participants?")) {
      try {
        await sendCallAction("host_end_room");
        showView("view-dashboard");
      } catch (error) {
        showNotification(error.message);
      }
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
  function updateToolButtons(paneId) {
    btnToggleChat.setAttribute("aria-expanded", paneId === "pane-chat");
    btnToggleParticipants.setAttribute("aria-expanded", paneId === "pane-participants");
    btnToggleStats.setAttribute("aria-expanded", paneId === "pane-stats");
  }

  function closeSidebar() {
    callSidebar.classList.add("hidden");
    state.isSidebarOpen = false;
    updateToolButtons();
  }

  function toggleSidebar(paneId) {
    if (state.isSidebarOpen && document.getElementById(paneId).classList.contains("active")) {
      closeSidebar();
    } else {
      callSidebar.classList.remove("hidden");
      state.isSidebarOpen = true;
      switchSidebarTab(paneId);
    }
  }

  function switchSidebarTab(paneId) {
    updateToolButtons(paneId);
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
  btnCloseSidebar.addEventListener("click", closeSidebar);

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
    if (!state.currentRoom) return;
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
    const selfInfo = document.createElement("div");
    selfInfo.className = "p-info";
    const selfName = document.createElement("span");
    selfName.textContent = `${state.currentUser?.username || "You"} (You)`;
    selfInfo.appendChild(selfName);
    if (state.currentRoom?.isHost) {
      const hostPill = document.createElement("span");
      hostPill.className = "host-pill";
      hostPill.textContent = "Host";
      selfInfo.appendChild(hostPill);
    }
    const selfMic = document.createElement("span");
    selfMic.className = `participant-mic-status${state.isAudioMuted ? " muted" : ""}`;
    selfMic.setAttribute("role", "img");
    selfMic.setAttribute("aria-label", state.isAudioMuted ? "Microphone muted" : "Microphone on");
    const selfMicIcon = document.createElement("span");
    selfMicIcon.className = "call-icon icon-mic";
    selfMicIcon.setAttribute("aria-hidden", "true");
    selfMic.appendChild(selfMicIcon);
    selfItem.appendChild(selfInfo);
    selfItem.appendChild(selfMic);
    participantsList.appendChild(selfItem);

    // Peers
    state.peers.forEach((peer, senderId) => {
      const item = document.createElement("li");
      item.className = "participant-item";

      const pInfo = document.createElement("div");
      pInfo.className = "p-info";
      const pName = document.createElement("span");
      pName.textContent = peer.name;
      pInfo.appendChild(pName);
      if (peer.isHost) {
        const peerHostPill = document.createElement("span");
        peerHostPill.className = "host-pill";
        peerHostPill.textContent = "Host";
        pInfo.appendChild(peerHostPill);
      }
      item.appendChild(pInfo);

      const actions = document.createElement("div");
      if (state.currentRoom?.isHost && state.currentRoom?.allowHostControls !== false) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn-kick";
        btn.dataset.id = peer.userId || senderId;
        btn.textContent = "Kick";
        btn.addEventListener("click", async () => {
          if (confirm(`Remove ${peer.name}?`)) {
            btn.disabled = true;
            try {
              await sendCallAction("host_kick", {
                target_user_id: peer.userId || senderId,
                target_numeric_id: senderId,
              });
            } catch (error) {
              showNotification(error.message);
            } finally {
              btn.disabled = false;
            }
          }
        });
        actions.appendChild(btn);
      }
      item.appendChild(actions);

      participantsList.appendChild(item);
    });
  }

  async function respondToPendingCandidate(userId, approved) {
    if (!userId || !state.currentRoom?.isHost) return;
    try {
      await sendCallAction("host_approve_join", {
        target_user_id: userId,
        approved: Boolean(approved),
      });
      state.pendingRequests = state.pendingRequests.filter((req) => req.user_id !== userId);
      updatePendingApprovalsUI();
    } catch (error) {
      showNotification(error.message);
    }
  }

  function updatePendingApprovalsUI() {
    const requests = state.currentRoom?.isHost ? state.pendingRequests : [];
    const count = requests.length;
    pendingCount.textContent = String(count);
    pendingBadge.textContent = String(count);
    pendingBadge.classList.toggle("hidden", count === 0);
    pendingApprovalsSection.classList.toggle("hidden", count === 0);
    pendingApprovalsList.innerHTML = "";

    requests.forEach((req) => {
      const li = document.createElement("li");
      li.className = "participant-item";

      const pInfo = document.createElement("div");
      pInfo.className = "p-info";
      const nameSpan = document.createElement("span");
      nameSpan.textContent = req.username || "Guest";
      pInfo.appendChild(nameSpan);
      li.appendChild(pInfo);

      const actions = document.createElement("div");
      actions.className = "pending-actions";

      const btnAdmit = document.createElement("button");
      btnAdmit.type = "button";
      btnAdmit.className = "btn-admit";
      btnAdmit.textContent = "Admit";
      btnAdmit.addEventListener("click", () => respondToPendingCandidate(req.user_id, true));

      const btnDecline = document.createElement("button");
      btnDecline.type = "button";
      btnDecline.className = "btn-decline";
      btnDecline.textContent = "Decline";
      btnDecline.addEventListener("click", () => respondToPendingCandidate(req.user_id, false));

      actions.appendChild(btnDecline);
      actions.appendChild(btnAdmit);
      li.appendChild(actions);
      pendingApprovalsList.appendChild(li);
    });

    if (count > 0) {
      const first = requests[0];
      approvalToastName.textContent = first.username || "Someone";
      approvalToast.dataset.userId = first.user_id;
      approvalToast.classList.remove("hidden");
    } else {
      delete approvalToast.dataset.userId;
      approvalToast.classList.add("hidden");
    }
  }

  btnToastAdmit.addEventListener("click", () => {
    const uid = approvalToast.dataset.userId;
    if (uid) respondToPendingCandidate(uid, true);
  });

  btnToastDecline.addEventListener("click", () => {
    const uid = approvalToast.dataset.userId;
    if (uid) respondToPendingCandidate(uid, false);
  });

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
    if (!state.currentRoom) return;
    const p = payload.participant || payload;
    const username = p.username || "New participant";
    const sid = p.numeric_id || p.user_id;
    const selfUid = state.currentUser?.userId;
    const selfSid = state.currentUser?.numericId;
    if (!sid || p.user_id === selfUid || sid === selfSid) return;
    updatePeerMedia(sid, p);
    showNotification(`${username} joined`);
    updateParticipantsListUI();
  });

  window.bridgeClient.on("room_state", (payload) => {
    if (!state.currentRoom) return;
    if (payload.status === "ROOM_ENDED") {
      window.screenShareManager.stop();
      showView("view-dashboard");
      showNotification("Meeting ended by host", 5000);
      return;
    }
    if (payload.host_user_id) {
      const isNowHost = payload.host_user_id === state.currentUser?.userId;
      state.currentRoom.isHost = isNowHost;
      localHostTag.classList.toggle("hidden", !isNowHost);
      btnHostEndCall.classList.toggle("hidden", !(isNowHost && state.currentRoom.allowHostControls !== false));
    }
    const participants = payload.participants || [];
    participants.forEach((p) => {
      const uid = p.user_id;
      const sid = p.numeric_id || uid;
      const selfUid = state.currentUser?.userId;
      const selfSid = state.currentUser?.numericId;
      if (uid !== selfUid && sid !== selfSid) {
        updatePeerMedia(sid, p);
      }
    });
    updateParticipantsListUI();
  });

  window.bridgeClient.on("peer_mute_state", (payload) => {
    if (!state.currentRoom) return;
    updatePeerMedia(payload.numeric_id || payload.user_id, payload);
  });

  window.bridgeClient.on("participant_left", (payload) => {
    if (!state.currentRoom) return;
    const wasHost = Boolean(state.currentRoom.isHost);
    let promotedToHost = false;
    if (payload.host_user_id) {
      const isNowHost = payload.host_user_id === state.currentUser?.userId;
      state.currentRoom.isHost = isNowHost;
      localHostTag.classList.toggle("hidden", !isNowHost);
      btnHostEndCall.classList.toggle("hidden", !(isNowHost && state.currentRoom.allowHostControls !== false));
      promotedToHost = !wasHost && isNowHost;
    }
    if (Array.isArray(payload.remaining_participants)) {
      payload.remaining_participants.forEach((p) => {
        const pid = String(p.numeric_id || p.user_id);
        const existing = state.peers.get(pid);
        if (existing) {
          existing.isHost = Boolean(p.is_host);
          if (p.user_id) existing.userId = p.user_id;
        }
      });
    }
    const sid = payload.numeric_id || payload.sender_id || payload.user_id;
    if (sid) {
      releasePeerSlot(sid);
    } else {
      updateParticipantsListUI();
    }
    if (Array.isArray(payload.pending_requests) && state.currentRoom.isHost) {
      state.pendingRequests = payload.pending_requests;
    }
    updatePendingApprovalsUI();
    if (promotedToHost) {
      showNotification(`You are now host (${payload.username || "previous host"} left)`);
    } else if (payload.reason === "KICKED_BY_HOST") {
      showNotification(`${payload.username || "Participant"} removed`);
    } else {
      showNotification(`${payload.username || "Participant"} left`);
    }
  });

  window.bridgeClient.on("join_approval_request", (payload) => {
    if (!state.currentRoom?.isHost) return;
    if (Array.isArray(payload.pending_requests)) {
      state.pendingRequests = payload.pending_requests;
    } else if (payload.user_id) {
      state.pendingRequests = [
        ...state.pendingRequests.filter((r) => r.user_id !== payload.user_id),
        { user_id: payload.user_id, username: payload.username || "Guest" },
      ];
    }
    updatePendingApprovalsUI();
    showNotification(`${payload.username || "Someone"} is waiting to join`);
  });

  window.bridgeClient.on("pending_list_updated", (payload) => {
    if (!state.currentRoom?.isHost) return;
    state.pendingRequests = Array.isArray(payload.pending_requests) ? payload.pending_requests : [];
    updatePendingApprovalsUI();
  });

  window.bridgeClient.on("join_approved", (payload) => {
    if (!isWaitingApproval && !pendingMeeting) return;
    const meeting = pendingMeeting;
    setWaitingApproval(false);
    devicePreview.stop("audio");
    const cameraStream = state.isVideoMuted ? undefined : devicePreview.takeCamera();
    const room = payload.room;
    const roomId = room?.room_id || meeting?.roomId || "";
    resetRoomForms();
    clearInviteFromAddress();
    if (payload.participant?.numeric_id != null) {
      state.currentUser.numericId = payload.participant.numeric_id;
    }
    enterMeetingRoom(
      roomId,
      room?.title || meeting?.title || "Meeting",
      Boolean(payload.participant?.is_host),
      room?.participants || [],
      cameraStream,
      [],
      room || {}
    );
  });

  window.bridgeClient.on("join_declined", (payload) => {
    if (!isWaitingApproval) return;
    setWaitingApproval(false);
    btnEnterMeeting.textContent = pendingMeeting?.create ? "Start call" : "Join now";
    btnEnterMeeting.disabled = previewBack.disabled = btnLogout.disabled = false;
    previewError.textContent = payload?.message || "Request declined";
    previewError.classList.remove("hidden");
  });

  window.bridgeClient.on("kicked", (msg) => {
    if (!state.currentRoom) return;
    window.screenShareManager.stop();
    showView("view-dashboard");
    showNotification(msg || "Removed from meeting by host", 5000);
  });

  window.bridgeClient.on("room_ended", (msg) => {
    if (!state.currentRoom) return;
    window.screenShareManager.stop();
    showView("view-dashboard");
    showNotification(msg || "Host ended the meeting", 5000);
  });

  window.bridgeClient.on("server_error", (payload) => {
    if (!state.currentRoom) return;
    showNotification(payload?.details || payload?.error || "Action could not be completed", 4000);
  });
});
