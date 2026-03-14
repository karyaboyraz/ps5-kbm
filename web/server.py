#!/usr/bin/env python3
"""
PS5 KBM Web Control Panel
Oyun profilleri, tuş mapping, sensitivity ayarları.
Port 8080'de çalışır.
"""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from http.server import HTTPServer, SimpleHTTPRequestHandler
import urllib.parse

BASE_DIR = Path(__file__).parent.parent
PROFILES_DIR = BASE_DIR / "profiles"
ACTIVE_PROFILE_FILE = BASE_DIR / "active_profile.txt"
KEYMAP_FILE = BASE_DIR / "keymap.json"
WEB_DIR = Path(__file__).parent

# Ensure profiles dir exists
PROFILES_DIR.mkdir(exist_ok=True)

DEFAULT_PROFILE = {
    "ps5_ip": "",
    "psn_user": "",
    "mouse_sensitivity": 5.5,
    "move_up": "KEY_W",
    "move_down": "KEY_S",
    "move_left": "KEY_A",
    "move_right": "KEY_D",
    "cross": "KEY_F",
    "circle": "KEY_ESC",
    "triangle": "KEY_TAB",
    "square": "KEY_R",
    "l1": "KEY_Q",
    "r1": "KEY_E",
    "l2": "BTN_RIGHT",
    "r2": "BTN_LEFT",
    "options": "KEY_BACKSPACE",
    "ps": "KEY_GRAVE",
    "l3": "KEY_LEFTSHIFT",
    "r3": "KEY_C",
    "touchpad": "KEY_M",
    "up": "KEY_1",
    "down": "KEY_2",
    "left": "KEY_3",
    "right": "KEY_4"
}


def get_profiles():
    profiles = {}
    for f in sorted(PROFILES_DIR.glob("*.json")):
        with open(f) as fp:
            profiles[f.stem] = json.load(fp)
    return profiles


def get_active_profile():
    if ACTIVE_PROFILE_FILE.exists():
        return ACTIVE_PROFILE_FILE.read_text().strip()
    return None


def set_active_profile(name):
    profile_path = PROFILES_DIR / f"{name}.json"
    if not profile_path.exists():
        return False
    # Copy to keymap.json
    with open(profile_path) as f:
        data = json.load(f)
    with open(KEYMAP_FILE, 'w') as f:
        json.dump(data, f, indent=2)
    ACTIVE_PROFILE_FILE.write_text(name)
    return True


def save_profile(name, data):
    profile_path = PROFILES_DIR / f"{name}.json"
    with open(profile_path, 'w') as f:
        json.dump(data, f, indent=2)
    # Aktif profil ise keymap.json'ı da güncelle (hot-reload için)
    if get_active_profile() == name:
        with open(KEYMAP_FILE, 'w') as f:
            json.dump(data, f, indent=2)


def delete_profile(name):
    profile_path = PROFILES_DIR / f"{name}.json"
    if profile_path.exists():
        profile_path.unlink()
    if get_active_profile() == name:
        ACTIVE_PROFILE_FILE.unlink(missing_ok=True)


def get_kbm_status():
    try:
        result = subprocess.run(
            ["pgrep", "-f", "ps5_kbm.py"],
            capture_output=True, text=True
        )
        running = result.returncode == 0
    except Exception:
        running = False
    return {"running": running, "active_profile": get_active_profile()}


def restart_kbm():
    """Restart via external bash script — web server'a dokunmaz."""
    VENV_PYTHON = str(BASE_DIR / "venv" / "bin" / "python3")
    KBM_SCRIPT = str(BASE_DIR / "ps5_kbm.py")

    # Restart script yaz
    script = str(BASE_DIR / "restart_kbm.sh")
    with open(script, "w") as f:
        f.write("#!/bin/bash\n")
        f.write("# ps5_kbm öldür (server.py'ye dokunma)\n")
        f.write("for pid in $(pgrep -f ps5_kbm.py); do\n")
        f.write("  if ! grep -q server /proc/$pid/cmdline 2>/dev/null; then\n")
        f.write("    kill -9 $pid 2>/dev/null\n")
        f.write("  fi\n")
        f.write("done\n")
        f.write("sleep 15\n")
        f.write(f"nice -n -20 {VENV_PYTHON} -u {KBM_SCRIPT} > /tmp/ps5kbm.log 2>&1 &\n")
    os.chmod(script, 0o755)

    # Ayrı process olarak çalıştır, web server bloklanmaz
    subprocess.Popen(
        ["sudo", "bash", script],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return True


class APIHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == '/api/profiles':
            self._json_response(get_profiles())

        elif parsed.path == '/api/status':
            self._json_response(get_kbm_status())

        elif parsed.path == '/api/active':
            self._json_response({"name": get_active_profile()})

        elif parsed.path == '/api/defaults':
            self._json_response(DEFAULT_PROFILE)

        else:
            super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        body = self._read_body()

        if parsed.path == '/api/profiles':
            data = json.loads(body)
            name = data.get("name", "").strip()
            profile = data.get("profile", DEFAULT_PROFILE)
            if not name:
                self._json_response({"error": "Name required"}, 400)
                return
            save_profile(name, profile)
            self._json_response({"ok": True})

        elif parsed.path == '/api/activate':
            data = json.loads(body)
            name = data.get("name", "")
            if set_active_profile(name):
                self._json_response({"ok": True})
            else:
                self._json_response({"error": "Profile not found"}, 404)

        elif parsed.path == '/api/delete':
            data = json.loads(body)
            name = data.get("name", "")
            delete_profile(name)
            self._json_response({"ok": True})

        elif parsed.path == '/api/restart':
            restart_kbm()
            self._json_response({"ok": True})

        else:
            self._json_response({"error": "Not found"}, 404)

    def _read_body(self):
        length = int(self.headers.get('Content-Length', 0))
        return self.rfile.read(length).decode()

    def _json_response(self, data, code=200):
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def log_message(self, format, *args):
        pass  # Quiet


def migrate_existing_keymap():
    """Migrate existing keymap.json to a profile if no profiles exist."""
    if not list(PROFILES_DIR.glob("*.json")) and KEYMAP_FILE.exists():
        with open(KEYMAP_FILE) as f:
            data = json.load(f)
        save_profile("default", data)
        set_active_profile("default")
        print("[WEB] Mevcut keymap.json 'default' profile olarak aktarildi")


if __name__ == "__main__":
    migrate_existing_keymap()
    server = HTTPServer(("0.0.0.0", 8080), APIHandler)
    print(f"[WEB] PS5 KBM Control Panel: http://0.0.0.0:8080")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[WEB] Kapatiliyor...")
        server.server_close()
