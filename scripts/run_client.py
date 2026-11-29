"""
Convenience Runner Script: Local Client Media Agent
Launches the background Python agent daemon connecting local media devices,
TLS TCP control connection, and localhost WebSocket bridge for the web browser.
"""

import sys
import os

# Add root directory to PYTHONPATH
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from client_agent.main import main
import asyncio

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
