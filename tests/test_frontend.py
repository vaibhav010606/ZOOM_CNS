"""
Phase 9 Test Suite: Frontend Web Interface Verification

Tests in this file:
  1. test_frontend_files_exist             — Verify all HTML, CSS, and JS files exist
  2. test_html_structure_and_element_ids   — Verify view IDs, buttons, video canvas tiles exist
  3. test_javascript_syntax_validity       — Verify JS files contain no syntax errors
  4. test_static_web_server_delivery       — Spin up local HTTP server and verify HTTP 200 for all assets
"""

import os
import re
import socket
import threading
import urllib.request
import pytest
from scripts.run_frontend_server import FrontendHTTPServer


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

    # Room Creation Host Controls
    assert 'id="create-room-id"' in html
    assert 'id="create-max-participants"' in html
    assert 'id="create-password"' in html
    assert 'id="create-require-approval"' in html
    assert 'id="create-allow-host-controls"' in html
    assert 'id="btn-create-copy-invite"' in html
    assert 'id="btn-preview-copy-invite"' in html

    # Script tags linked
    assert 'src="js/ws_bridge.js"' in html
    assert 'src="js/screen_share.js"' in html
    assert 'src="js/app.js"' in html


def test_javascript_syntax_validity():
    """Verify JavaScript files do not have unbalanced brackets or syntax anomalies."""
    js_files = ["ws_bridge.js", "screen_share.js", "device_preview.js", "app.js"]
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


def test_app_js_in_call_host_and_termination_handlers():
    """Verify frontend handles kick user_id, host transfer controls, and non-blocking termination."""
    app_path = os.path.join(FRONTEND_DIR, "js", "app.js")
    with open(app_path, "r", encoding="utf-8") as f:
        code = f.read()

    assert "target_user_id: peer.userId || senderId" in code
    assert "payload.host_user_id" in code
    assert "btnHostEndCall.classList.toggle" in code
    assert "localHostTag.classList.toggle" in code
    assert "alert(" not in code
    assert "createRequireApproval" in code
    assert "createAllowHostControls" in code
    assert "createMaxParticipantsSelect" in code
    assert "host_approve_join" in code
    assert "join_approved" in code
    assert "join_declined" in code


def test_static_web_server_delivery():
    """Serve all assets even when the browser opens a connection before sending a request."""
    with FrontendHTTPServer(("127.0.0.1", 0)) as httpd:
        port = httpd.server_address[1]
        server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        server_thread.start()

        base_url = f"http://127.0.0.1:{port}"

        try:
            with socket.create_connection(httpd.server_address, timeout=2):
                with urllib.request.urlopen(f"{base_url}/index.html", timeout=2) as response:
                    assert response.status == 200
                    assert "<!DOCTYPE html>" in response.read().decode("utf-8")

                with urllib.request.urlopen(f"{base_url}/css/styles.css", timeout=2) as response:
                    assert response.status == 200
                    assert "video-grid" in response.read().decode("utf-8")

                for js_file in ["ws_bridge.js", "screen_share.js", "device_preview.js", "app.js"]:
                    with urllib.request.urlopen(f"{base_url}/js/{js_file}", timeout=2) as response:
                        assert response.status == 200
                        assert len(response.read()) > 50
        finally:
            httpd.shutdown()
            server_thread.join()
