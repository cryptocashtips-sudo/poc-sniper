import os
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading

FLAG_FILE = os.path.expanduser("~/poc_sniper/bot_enabled.flag")
PORT = 8080

_paper_ref = None


def register_paper(paper):
    global _paper_ref
    _paper_ref = paper


def is_enabled() -> bool:
    if not os.path.exists(FLAG_FILE):
        return True
    try:
        return open(FLAG_FILE).read().strip().lower() not in ("0", "off", "false", "no")
    except OSError:
        return True


def set_enabled(enabled: bool):
    with open(FLAG_FILE, "w") as f:
        f.write("on\n" if enabled else "off\n")


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        if self.path == "/status":
            self._send(200, {"enabled": is_enabled()})
        elif self.path == "/stats":
            if _paper_ref is None:
                self._send(200, {"error": "paper executor not registered"})
            else:
                self._send(200, _paper_ref.stats())
        else:
            self._send(404, {"error": "use /status, /stats, /on, /off"})

    def do_POST(self):
        if self.path == "/on":
            set_enabled(True)
            self._send(200, {"enabled": True})
        elif self.path == "/off":
            set_enabled(False)
            self._send(200, {"enabled": False})
        else:
            self._send(404, {"error": "use /on or /off"})

    def log_message(self, fmt, *args):
        pass


def start_server():
    srv = HTTPServer(("127.0.0.1", PORT), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv
