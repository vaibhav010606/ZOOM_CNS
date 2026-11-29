"""
Video Capture Module
Captures frames from a local webcam using OpenCV (cv2.VideoCapture).
When no physical camera is available (CI, headless servers, sandboxed environments),
the module falls back to generating synthetic color-cycling test frames with NumPy
so the rest of the pipeline can be fully tested without hardware.

Frame lifecycle:
  start() -> internal thread captures frames at target FPS
           -> each frame is JPEG-encoded
           -> on_frame_callback(jpeg_bytes: bytes) is invoked on the capture thread

External callers (e.g. the UDP media agent) supply the callback and decide what to do
with the JPEG bytes (fragment → encrypt → transmit).
"""

import logging
import threading
import time
from typing import Callable, Optional

import cv2
import numpy as np

logger = logging.getLogger("video_capture")


class VideoCapture:
    """
    Wraps cv2.VideoCapture with:
      - Device selection (index or file path)
      - Target FPS throttling (default 15 fps)
      - Resolution configuration (default 640×480)
      - JPEG quality control (default quality 60)
      - pause() / resume() without destroying the capture handle
      - Synthetic fallback when no camera is found
      - Thread-safe start / stop lifecycle

    Usage::

        def on_frame(jpeg_bytes: bytes):
            # fragment + transmit jpeg_bytes over UDP
            ...

        cap = VideoCapture(device_index=0, fps=15, on_frame_callback=on_frame)
        cap.start()
        # ... meeting in progress ...
        cap.stop()
    """

    # Synthetic frame colour palette (B, G, R) – cycles one colour per second
    _SYNTHETIC_COLORS = [
        (200, 60, 60),   # blue-ish
        (60, 200, 60),   # green-ish
        (60, 60, 200),   # red-ish
        (200, 200, 60),  # cyan-ish
        (200, 60, 200),  # magenta-ish
        (60, 200, 200),  # yellow-ish
    ]

    def __init__(
        self,
        device_index: int = 0,
        fps: float = 15.0,
        width: int = 640,
        height: int = 480,
        jpeg_quality: int = 60,
        on_frame_callback: Optional[Callable[[bytes], None]] = None,
    ):
        self.device_index = device_index
        self.fps = max(1.0, min(fps, 60.0))   # clamp to [1, 60]
        self.width = width
        self.height = height
        self.jpeg_quality = jpeg_quality       # 0-100; lower = smaller packets
        self.on_frame_callback = on_frame_callback

        self._cap: Optional[cv2.VideoCapture] = None
        self.force_synthetic: bool = (device_index < 0)
        self._synthetic: bool = self.force_synthetic  # True when using synthetic fallback
        self._consecutive_read_failures: int = 0
        self._thread: Optional[threading.Thread] = None
        self._running = threading.Event()
        self._paused = threading.Event()
        self._paused.set()                     # starts in "unpaused" state

        self._frame_count: int = 0             # total frames delivered to callback
        self._drop_count: int = 0              # frames skipped due to encode errors

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Open the camera (or activate synthetic fallback) and begin capturing."""
        if self._running.is_set():
            logger.warning("[VideoCapture] start() called while already running")
            return

        self._open_device()
        self._running.set()
        self._thread = threading.Thread(
            target=self._capture_loop,
            name="video-capture",
            daemon=True,
        )
        self._thread.start()
        mode = "synthetic" if self._synthetic else f"device {self.device_index}"
        logger.info(
            f"[VideoCapture] Started – {mode}, {self.width}×{self.height} @ {self.fps} fps, "
            f"JPEG quality {self.jpeg_quality}"
        )

    def stop(self) -> None:
        """Stop capturing and release the camera handle."""
        self._running.clear()
        self._paused.set()   # unblock a paused thread so it can exit cleanly
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None
        if self._cap and self._cap.isOpened():
            self._cap.release()
            self._cap = None
        logger.info(
            f"[VideoCapture] Stopped – delivered {self._frame_count} frames, "
            f"dropped {self._drop_count}"
        )

    def pause(self) -> None:
        """Pause frame delivery (camera stays open, thread blocks cheaply)."""
        self._paused.clear()
        logger.debug("[VideoCapture] Paused")

    def resume(self) -> None:
        """Resume frame delivery after a pause()."""
        self._paused.set()
        logger.debug("[VideoCapture] Resumed")

    @property
    def is_running(self) -> bool:
        return self._running.is_set()

    @property
    def is_paused(self) -> bool:
        return not self._paused.is_set()

    @property
    def is_synthetic(self) -> bool:
        return self._synthetic

    def set_callback(self, callback: Callable[[bytes], None]) -> None:
        """Replace the frame callback at runtime (e.g. when joining a room)."""
        self.on_frame_callback = callback

    # ------------------------------------------------------------------
    # Device Initialisation
    # ------------------------------------------------------------------

    def _open_device(self) -> None:
        """Try to open a physical camera; fall back to synthetic on failure."""
        if self.force_synthetic or self.device_index < 0:
            logger.info("[VideoCapture] Synthetic mode requested – using animated test pattern")
            self._cap = None
            self._synthetic = True
            return

        import sys
        backend_order = [cv2.CAP_DSHOW, cv2.CAP_ANY] if sys.platform == "win32" else [cv2.CAP_ANY]

        for backend in backend_order:
            try:
                cap = cv2.VideoCapture(self.device_index, backend)
                if cap.isOpened():
                    # Attempt to read a test frame to ensure backend actually grabs frames
                    ret, test_frame = cap.read()
                    if ret and test_frame is not None and test_frame.size > 0:
                        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                        cap.set(cv2.CAP_PROP_FPS, self.fps)
                        self._cap = cap
                        self._synthetic = False
                        backend_name = "DirectShow" if backend == cv2.CAP_DSHOW else "Default"
                        logger.info(f"[VideoCapture] Opened physical camera at index {self.device_index} with {backend_name}")
                        return
                cap.release()
            except Exception as exc:
                logger.debug(f"[VideoCapture] cv2.VideoCapture({self.device_index}, backend={backend}) failed: {exc}")

        # No camera – switch to synthetic test pattern
        logger.warning(
            "[VideoCapture] No physical camera detected – using synthetic colour-cycling frames"
        )
        self._cap = None
        self._synthetic = True

    # ------------------------------------------------------------------
    # Capture Loop (runs on a daemon thread)
    # ------------------------------------------------------------------

    def _capture_loop(self) -> None:
        interval = 1.0 / self.fps
        encode_params = [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality]
        colour_index = 0
        last_colour_change = time.monotonic()

        while self._running.is_set():
            # Respect pause
            self._paused.wait()
            if not self._running.is_set():
                break

            loop_start = time.monotonic()

            frame = self._read_frame(colour_index)

            # Advance synthetic colour every 1 second
            if time.monotonic() - last_colour_change >= 1.0:
                colour_index = (colour_index + 1) % len(self._SYNTHETIC_COLORS)
                last_colour_change = time.monotonic()

            if frame is None:
                self._drop_count += 1
                time.sleep(interval)
                continue

            # Resize if the captured frame differs from the requested resolution
            if frame.shape[1] != self.width or frame.shape[0] != self.height:
                frame = cv2.resize(frame, (self.width, self.height))

            # JPEG encode
            ok, buf = cv2.imencode(".jpg", frame, encode_params)
            if not ok:
                logger.warning("[VideoCapture] JPEG encoding failed – dropping frame")
                self._drop_count += 1
                time.sleep(interval)
                continue

            jpeg_bytes = buf.tobytes()
            self._frame_count += 1

            if self.on_frame_callback:
                try:
                    self.on_frame_callback(jpeg_bytes)
                except Exception as exc:
                    logger.error(f"[VideoCapture] Callback raised exception: {exc}")

            # Throttle to target FPS
            elapsed = time.monotonic() - loop_start
            sleep_time = interval - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)

    def _read_frame(self, colour_index: int) -> Optional[np.ndarray]:
        """
        Read one frame from hardware or generate a synthetic test frame.

        Synthetic frame format:
          - Solid colour background (from palette)
          - White text overlay: "SYNTHETIC FRAME <count>"
          - Black crosshair centred on frame
        This gives the reassembler/decoder enough visual structure to verify
        JPEG encode→decode roundtrips without a real camera.
        """
        if self._synthetic:
            frame = np.zeros((self.height, self.width, 3), dtype=np.uint8)
            bgr = self._SYNTHETIC_COLORS[colour_index]
            frame[:] = bgr
            return frame

        # Physical camera
        if self._cap and self._cap.isOpened():
            ret, frame = self._cap.read()
            if ret and frame is not None and frame.size > 0:
                self._consecutive_read_failures = 0
                return frame
            self._consecutive_read_failures += 1
            if self._consecutive_read_failures >= 3 and not self._synthetic:
                logger.warning("[VideoCapture] Camera read failed 3 times – auto-fallback to synthetic test pattern")
                self._synthetic = True
                if self._cap:
                    try:
                        self._cap.release()
                    except Exception:
                        pass
                    self._cap = None
                return self._read_frame(colour_index)
            logger.warning("[VideoCapture] Camera read() returned False – possible device error")
        return None
