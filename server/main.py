"""
Production Central Server Executable Entry Point
Spawns the Async TLS TCP Control Server and the Opaque UDP Media Relay Server
in a single unified asyncio event loop with graceful shutdown handling.
"""

import argparse
import asyncio
import logging
import signal
import sys
from server.control.tcp_server import AsyncTCPServer
from server.control.message_handler import ControlHandler
from server.config import SUPABASE_URL, SUPABASE_SECRET_KEY, SUPABASE_PUBLISHABLE_KEY
from server.database.db import Database
from server.rooms.room_manager import RoomManager
from server.media.udp_relay import UDPRelayServer
from server.security.tls_context import create_server_ssl_context

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] (%(name)s) %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("server_main")


def parse_args():
    parser = argparse.ArgumentParser(description="Secure Video/Audio Call App - Production Central Server")
    parser.add_argument("--tcp-host", default="0.0.0.0", help="TCP Control Server bind address (default: 0.0.0.0)")
    parser.add_argument("--tcp-port", type=int, default=8443, help="TCP Control Server TLS port (default: 8443)")
    parser.add_argument("--udp-host", default="0.0.0.0", help="UDP Media Relay bind address (default: 0.0.0.0)")
    parser.add_argument("--udp-port", type=int, default=9000, help="UDP Media Relay port (default: 9000)")
    parser.add_argument("--cert", default="certificates/server.crt", help="Server TLS certificate path")
    parser.add_argument("--key", default="certificates/server.key", help="Server TLS private key path")
    parser.add_argument("--db", default="sqlite:///database.db", help="SQLAlchemy database URL")
    return parser.parse_args()


class CentralServerDaemon:
    """Orchestrates both the TLS TCP control server and the UDP media relay."""

    def __init__(
        self,
        tcp_host: str = "0.0.0.0",
        tcp_port: int = 8443,
        udp_host: str = "0.0.0.0",
        udp_port: int = 9000,
        cert_path: str = "certificates/server.crt",
        key_path: str = "certificates/server.key",
        db_url: str = "sqlite:///database.db",
    ):
        self.tcp_host = tcp_host
        self.tcp_port = tcp_port
        self.udp_host = udp_host
        self.udp_port = udp_port
        self.cert_path = cert_path
        self.key_path = key_path
        self.db_url = db_url

        self.db = Database(self.db_url)
        self.room_mgr = RoomManager()
        ssl_ctx = create_server_ssl_context(self.cert_path, self.key_path)
        self.tcp_server = AsyncTCPServer(host=self.tcp_host, port=self.tcp_port, ssl_context=ssl_ctx)
        self.udp_relay = UDPRelayServer(host=self.udp_host, port=self.udp_port)
        self.handler = ControlHandler(
            use_supabase_auth=bool(SUPABASE_URL and SUPABASE_SECRET_KEY and SUPABASE_PUBLISHABLE_KEY),
            server=self.tcp_server,
            database=self.db,
            room_manager=self.room_mgr,
            udp_relay_port=self.udp_port,
            udp_relay=self.udp_relay,
        )

    async def start(self) -> None:
        """Starts both TCP control and UDP relay servers."""
        await self.tcp_server.start()
        await self.udp_relay.start()
        logger.info("=" * 65)
        logger.info(f" CNS Central Conferencing Server Active")
        logger.info(f" TLS TCP Control Server : {self.tcp_host}:{self.tcp_port}")
        logger.info(f" UDP Media Relay Server : {self.udp_host}:{self.udp_port}")
        logger.info("=" * 65)

    async def stop(self) -> None:
        """Gracefully shuts down all servers and database connections."""
        logger.info("[*] Shutting down Central Conferencing Server...")
        self.udp_relay.close()
        await self.tcp_server.stop()
        logger.info("[+] Central Server stopped successfully.")


async def main():
    args = parse_args()
    daemon = CentralServerDaemon(
        tcp_host=args.tcp_host,
        tcp_port=args.tcp_port,
        udp_host=args.udp_host,
        udp_port=args.udp_port,
        cert_path=args.cert,
        key_path=args.key,
        db_url=args.db,
    )

    await daemon.start()

    stop_event = asyncio.Event()

    def _sig_handler():
        logger.info("[*] Termination signal received...")
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _sig_handler)
        except NotImplementedError:
            pass

    try:
        await stop_event.wait()
    except (asyncio.CancelledError, KeyboardInterrupt):
        pass
    finally:
        await daemon.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
