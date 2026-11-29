"""
Static Web Server for Frontend Interface
Serves the HTML5/CSS3/Vanilla JS single-page application on http://127.0.0.1:8000.
"""

import argparse
import http.server
import logging
import os
import socketserver
import sys

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("web_server")

FRONTEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "frontend"))


class NoCacheHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    """Serves static files with zero-caching headers for rapid frontend dev."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=FRONTEND_DIR, **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()


def main():
    parser = argparse.ArgumentParser(description="Serve the Secure Conferencing Web Frontend")
    parser.add_argument("--host", default="0.0.0.0", help="Host interface to bind (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8000, help="HTTP port (default: 8000)")
    parser.add_argument("--ssl", action="store_true", help="Enable HTTPS mode using certificates")
    parser.add_argument("--cert", default="certificates/server.crt", help="TLS certificate path")
    parser.add_argument("--key", default="certificates/server.key", help="TLS private key path")
    args = parser.parse_args()

    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer((args.host, args.port), NoCacheHTTPRequestHandler) as httpd:
        proto = "http"
        if args.ssl and os.path.exists(args.cert) and os.path.exists(args.key):
            import ssl
            ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ssl_ctx.load_cert_chain(certfile=args.cert, keyfile=args.key)
            httpd.socket = ssl_ctx.wrap_socket(httpd.socket, server_side=True)
            proto = "https"
        logger.info("=" * 65)
        logger.info(f" Web Frontend running at: {proto}://{args.host}:{args.port}")
        logger.info(f" Serving root: {FRONTEND_DIR}")
        logger.info("=" * 65)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            logger.info("[*] Shutting down web server...")
            httpd.shutdown()


if __name__ == "__main__":
    main()
