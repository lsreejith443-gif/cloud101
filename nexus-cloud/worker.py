"""One local web service per process. Closing the controller closes stdin."""
import json
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

folder = Path(sys.argv[1])
kind = sys.argv[2]


class Service(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/health":
            data = {"ok": True, "app": folder.name}
        elif path != "/":
            return self.send_error(404)
        elif kind == "site":
            try:
                content = (folder / "index.html").read_bytes()
            except OSError:
                return self.send_error(500, "Cannot read index.html")
            return self.reply(content, "text/html")
        elif kind == "clock":
            data = {"time": datetime.now().astimezone().isoformat()}
        else:
            data = {"app": folder.name, "message": "Hello from Nexus Cloud!"}
        self.reply(json.dumps(data, indent=2).encode(), "application/json")

    def reply(self, content, mime):
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, fmt, *args):
        if self.path != "/health":
            print(fmt % args, flush=True)


with ThreadingHTTPServer(("127.0.0.1", 0), Service) as server:
    print(server.server_port, flush=True)
    threading.Thread(target=lambda: (sys.stdin.read(), server.shutdown()), daemon=True).start()
    server.serve_forever(0.1)

