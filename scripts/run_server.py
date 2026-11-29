"""
Convenience Runner Script: Central Conferencing Server
Launches the Central TLS TCP Control Server and Opaque UDP Media Relay.
"""

import sys
import os

# Add root directory to PYTHONPATH
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from server.main import main
import asyncio

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
