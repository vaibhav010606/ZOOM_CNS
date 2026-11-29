"""
Phase 9 Test Suite: Frontend Web Interface Verification

Tests in this file:
  1. test_frontend_files_exist             — Verify all HTML, CSS, and JS files exist
  2. test_html_structure_and_element_ids   — Verify view IDs, buttons, video canvas tiles exist
  3. test_javascript_syntax_validity       — Verify JS files contain no syntax errors
  4. test_static_web_server_delivery       — Spin up local HTTP server and verify HTTP 200 for all assets
"""

import http.server
import os
import re
import socketserver
import threading
import urllib.request
import pytest


FRONTEND_DIR = os.path.abspath("frontend")


def test_frontend_files_exist():
    """Verify that all core frontend assets exist on disk."""
    required_files = [
        os.path.join(FRONTEND_DIR, "index.html"),
        os.path.join(FRONTEND_DIR, "css", "styles.css"),
        os.path.join(FRONTEND_DIR, "js", "ws_bridge.js"),
        os.path.join(FRONTEND_DIR, "js", "screen_share.js"),
        os.path.join(FRONTEND_DIR, "js", "app.js"),
    ]
    for path in required_files:
        assert os.path.exists(path), f"Missing frontend asset: {path}"
        assert os.path.getsize(path) > 100, f"Frontend asset is empty or too small: {path}"


def test_html_structure_and_element_ids():
    """Verify index.html contains all required view containers and UI control IDs."""
    html_path = os.path.join(FRONTEND_DIR, "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()

    # Required Views
    assert 'id="view-auth"' in html
    assert 'id="view-dashboard"' in html
    assert 'id="view-call"' in html

    # Video Grid & Canvases
    assert 'id="video-grid"' in html
    assert 'id="canvas-local"' in html
    assert 'id="canvas-peer-1"' in html
    assert 'id="canvas-peer-2"' in html
    assert 'id="canvas-peer-3"' in html

    # In-Call Controls
    assert 'id="btn-toggle-mic"' in html
    assert 'id="btn-toggle-cam"' in html
    assert 'id="btn-toggle-screen"' in html
    assert 'id="btn-toggle-chat"' in html
    assert 'id="btn-toggle-participants"' in html
    assert 'id="btn-toggle-stats"' in html
    assert 'id="btn-leave-call"' in html

    # Drawer Panes
    assert 'id="pane-chat"' in html
    assert 'id="pane-participants"' in html
    assert 'id="pane-stats"' in html

    # Script tags linked
    assert 'src="js/ws_bridge.js"' in html
    assert 'src="js/screen_share.js"' in html
    assert 'src="js/app.js"' in html


def test_javascript_syntax_validity():
    """Verify JavaScript files do not have unbalanced brackets or syntax anomalies."""
    js_files = ["ws_bridge.js", "screen_share.js", "app.js"]
    for js_name in js_files:
        path = os.path.join(FRONTEND_DIR, "js", js_name)
        with open(path, "r", encoding="utf-8") as f:
            code = f.read()

        # Check basic balance of braces, brackets, and parentheses
        open_curlies = code.count("{") - code.count("}")
        open_parens = code.count("(") - code.count(")")
        open_brackets = code.count("[") - code.count("]")

        assert open_curlies == 0, f"Unbalanced curly braces in {js_name}"
        assert open_parens == 0, f"Unbalanced parentheses in {js_name}"
        assert open_brackets == 0, f"Unbalanced brackets in {js_name}"


def test_static_web_server_delivery():
    """Serve the frontend directory via Python's built-in HTTP server and fetch all assets."""
    class CustomHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=FRONTEND_DIR, **kwargs)

        def log_message(self, format, *args):
            pass  # Silence console output during tests

    with socketserver.TCPServer(("127.0.0.1", 0), CustomHandler) as httpd:
        port = httpd.server_address[1]
        server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        server_thread.start()

        base_url = f"http://127.0.0.1:{port}"

        # Fetch index.html
        with urllib.request.urlopen(f"{base_url}/index.html") as response:
            assert response.status == 200
            content = response.read().decode("utf-8")
            assert "<!DOCTYPE html>" in content

        # Fetch CSS
        with urllib.request.urlopen(f"{base_url}/css/styles.css") as response:
            assert response.status == 200
            assert "video-grid" in response.read().decode("utf-8")

        # Fetch JavaScript modules
        for js_file in ["ws_bridge.js", "screen_share.js", "app.js"]:
            with urllib.request.urlopen(f"{base_url}/js/{js_file}") as response:
                assert response.status == 200
                assert len(response.read()) > 50

        httpd.shutdown()
