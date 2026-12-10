"""
Cross-platform UDP transport hardening helpers.

On Windows, Python's ProactorEventLoop (_ProactorDatagramTransport) stops
scheduling IOCP reads after an OSError such as WinError 10054
(WSAECONNRESET triggered by ICMP Port Unreachable from a closed peer port).
Disabling SIO_UDP_CONNRESET and recovering the read loop on error keeps both
the central UDP relay and client UDP sockets alive across peer disconnects.
"""

import ctypes
import logging
import socket
import sys
from typing import Any, Optional

logger = logging.getLogger("udp_transport")

_SIO_UDP_CONNRESET = -1744830452  # 0x9800000C
_UDP_SOCKET_BUFFER_BYTES = 524288  # 512 KB for fragmented JPEG video bursts


def configure_udp_transport(transport: Any) -> None:
    """Apply buffer sizing and Windows SIO_UDP_CONNRESET suppression to a UDP transport."""
    if transport is None:
        return
    sock: Optional[socket.socket] = transport.get_extra_info("socket")
    if sock is None:
        return

    for opt in (socket.SO_RCVBUF, socket.SO_SNDBUF):
        try:
            sock.setsockopt(socket.SOL_SOCKET, opt, _UDP_SOCKET_BUFFER_BYTES)
        except OSError:
            pass

    if sys.platform == "win32":
        try:
            ws2_32 = ctypes.windll.ws2_32
            disable = ctypes.c_int(0)
            bytes_returned = ctypes.c_ulong(0)
            ws2_32.WSAIoctl(
                sock.fileno(),
                _SIO_UDP_CONNRESET,
                ctypes.byref(disable),
                ctypes.sizeof(disable),
                None,
                0,
                ctypes.byref(bytes_returned),
                None,
                None,
            )
        except Exception as exc:
            logger.debug(f"[!] Could not disable SIO_UDP_CONNRESET: {exc}")


def recover_udp_transport(transport: Any, exc: Optional[BaseException] = None) -> None:
    """Re-arm ProactorEventLoop UDP reads if an OSError interrupted _loop_reading."""
    if exc is not None:
        logger.debug(f"[!] UDP transport reported socket error: {exc}")
    if transport is None or transport.is_closing():
        return
    loop = getattr(transport, "_loop", None)
    loop_reading = getattr(transport, "_loop_reading", None)
    if (
        loop is not None
        and not loop.is_closed()
        and callable(loop_reading)
        and getattr(transport, "_read_fut", "sentinel") is None
    ):
        loop.call_soon(loop_reading)
