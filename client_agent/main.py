"""
Client Media Agent Executable Entry Point
Launches the background Python agent daemon connecting local media devices,
TLS TCP control connection, and localhost WebSocket bridge for the browser.
"""

import argparse
import asyncio
import logging
import signal
import sys
from client_agent.agent import LocalMediaAgent

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] (%(name)s) %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("main_agent")


def parse_args():
    parser = argparse.ArgumentParser(description="Secure Video/Audio Call App - Local Media Agent")
    parser.add_argument("--tcp-host", default="127.0.0.1", help="Central TCP Server host")
    parser.add_argument("--tcp-port", type=int, default=8443, help="Central TCP Server TLS port")
    parser.add_argument("--udp-host", default="127.0.0.1", help="Central UDP Relay host")
    parser.add_argument("--udp-port", type=int, default=9000, help="Central UDP Relay port")
    parser.add_argument("--ws-host", default="127.0.0.1", help="Localhost WebSocket bridge host")
    parser.add_argument("--ws-port", type=int, default=8765, help="Localhost WebSocket bridge port")
    parser.add_argument("--token", default=None, help="Bridge security token (auto-generated if omitted)")
    parser.add_argument("--ca-cert", default="certificates/ca.crt", help="CA Certificate file path")
    parser.add_argument(
        "--no-check-hostname",
        action="store_true",
        help="Disable TLS hostname check (useful when connecting to remote IP on LAN)",
    )
    parser.add_argument(
        "--synthetic-video",
        action="store_true",
        help="Force synthetic animated video pattern (does not access physical webcam)",
    )
    parser.add_argument("--device-index", type=int, default=0, help="Camera device index (-1 for synthetic)")
    parser.add_argument("--ws-ssl", action="store_true", help="Enable TLS (WSS) on the WebSocket bridge")
    parser.add_argument("--ws-cert", default="certificates/server.crt", help="WebSocket TLS cert path")
    parser.add_argument("--ws-key", default="certificates/server.key", help="WebSocket TLS key path")
    return parser.parse_args()


async def main():
    args = parse_args()
    check_hostname = False if args.no_check_hostname else None
    dev_index = -1 if args.synthetic_video else args.device_index
    ws_cert = args.ws_cert if args.ws_ssl else None
    ws_key = args.ws_key if args.ws_ssl else None
    agent = LocalMediaAgent(
        tcp_host=args.tcp_host,
        tcp_port=args.tcp_port,
        ca_cert_path=args.ca_cert,
        udp_relay_host=args.udp_host,
        udp_relay_port=args.udp_port,
        ws_host=args.ws_host,
        ws_port=args.ws_port,
        bridge_token=args.token,
        video_device_index=dev_index,
        check_hostname=check_hostname,
        ws_ssl_cert=ws_cert,
        ws_ssl_key=ws_key,
    )

    await agent.start()
    logger.info("=" * 65)
    logger.info(f" Local Media Agent ready!")
    logger.info(f" WebSocket Bridge: ws://{args.ws_host}:{args.ws_port}")
    logger.info(f" Bridge Auth Token: {agent.bridge.bridge_token}")
    logger.info("=" * 65)

    stop_event = asyncio.Event()

    def _sig_handler():
        logger.info("[*] Shutdown signal received...")
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _sig_handler)
        except NotImplementedError:
            pass  # Windows does not support add_signal_handler for all signals

    try:
        await stop_event.wait()
    except (asyncio.CancelledError, KeyboardInterrupt):
        pass
    finally:
        await agent.stop()
        logger.info("[*] Agent clean exit.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
