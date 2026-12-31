"""Nexus Cloud local controller. Run with Python 3.10+."""
import json
import re
import nexus_tls
import owner
import deploy
import github_auth
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parent
APPS = ROOT / "apps"
WEB = ROOT / "web"

LOCK = threading.RLock()
LOCAL = build_opener(ProxyHandler({}))
services = {}
events = deque(maxlen=300)


def log(name, message, level="info"):
    with LOCK:
        events.append([time.strftime("%H:%M:%S"), name, message[:500], level])


class App:
    def __init__(self, name, kind):
        self.name, self.kind = name, kind
        self.process = None
        self.port = None
        self.started = 0

    def read_logs(self, stream):
        with stream:
            for line in stream:
                log(self.name, line.strip())

    def start(self):
        if self.process and self.process.poll() is None:
            return
        log(self.name, "Starting Python worker…")
        p = subprocess.Popen(
            [sys.executable, "-I", "-u", str(ROOT / "worker.py"), str(APPS / self.name), self.kind],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="replace")
        self.process = p
        try:
            self.port = int(p.stdout.readline())
            self.started = time.monotonic()
            threading.Thread(target=self.read_logs, args=(p.stdout,), daemon=True).start()
            log(self.name, f"Listening at http://127.0.0.1:{self.port}  •  PID {p.pid}", "ok")
        except Exception:
            self.stop()
            raise

    def stop(self):
        p = self.process
        if p:
            p.stdin.close()
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            log(self.name, "Worker stopped", "warn")
        self.process = self.port = None

    def snapshot(self):
        state = "Stopped"
        p = self.process
        if p and p.poll() is not None:
            if self.port:
                log(self.name, f"Worker exited with code {p.returncode}", "warn")
                self.port = None
                p.stdin.close()
            state = "Exited"
        elif p:
            try:
                with LOCAL.open(f"http://127.0.0.1:{self.port}/health", timeout=.4) as r:
                    state = "Running" if json.load(r).get("app") == self.name else "Unhealthy"
            except (OSError, ValueError):
                state = "Unhealthy"
        return dict(name=self.name, kind=self.kind, port=self.port, state=state,
                    pid=p.pid if self.port else None,
                    uptime=int(time.monotonic()-self.started) if self.port else 0)


def register(name, kind, create=False):
    if not re.fullmatch("[a-z][a-z0-9-]{0,31}", name) or kind not in ("site", "api", "clock"):
        raise ValueError("Use a lowercase name and an available template.")
    folder = APPS / name
    if create:
        if folder.exists() or name in services:
            raise ValueError("This name is already in use.")
        folder.mkdir()
        if kind == "site":
            (folder / "index.html").write_text(
                f'<!doctype html><meta charset="utf-8"><title>{name}</title>'
                '<style>body{font:20px system-ui;margin:15vh 10%;color:#182342}b{color:#4556dd}</style>'
                f'<b>Nexus Cloud</b><h1>{name} is live.</h1><p>Edit apps/{name}/index.html and refresh this page.</p>',
                encoding="utf8")
        (folder / "template.txt").write_text(kind)
    services[name] = App(name, kind)


class Dashboard(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, mime="application/json", code=200):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Host") != HOST:
            return self.send_error(403)
        if self.path == "/account":
            return self.reply(dict(setup=not owner.file.exists()))
        if self.path == "/api":
            user = owner.current(self.headers.get("X-Nexus"))
            if not user:
                return self.reply({"error":"Please sign in."},code=401)
            docker = deploy.engine()
            with LOCK:
                apps = [a.snapshot() for a in services.values()]
                return self.reply(dict(apps=apps, logs=list(events), user=user,docker=docker,github=github_auth.snapshot(),git=bool(deploy.shutil.which("git"))))
        files = {"/": ("index.html", "text/html; charset=utf-8"),
                 "/icons.js": ("icons.js", "text/javascript"), "/dm.woff2": ("dm.woff2", "font/woff2")}
        if self.path not in files:
            return self.send_error(404)
        file, mime = files[self.path]
        self.reply((WEB / file).read_bytes(), mime)

    def do_POST(self):
        if (self.path not in ("/api","/account") or self.headers.get("Host") != HOST or
                self.headers.get("Origin") != URL or self.headers.get_content_type() != "application/json"):
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 1024:
                raise ValueError("Invalid request size")
            data = json.loads(self.rfile.read(size))
            key = self.headers.get("X-Nexus")
            if self.path == "/account":
                if data["action"] == "logout":
                    with owner.lock:
                        owner.sessions.pop(key, None)
                    return self.reply({"ok":True})
                return self.reply({"token":owner.authenticate(data)})
            if not owner.current(key):
                return self.reply({"error":"Please sign in."},code=401)
            if data["action"] in ("github-login","github-refresh"):
                github_auth.update(data["action"] == "github-login")
                return self.reply({"ok":True})
            if data["action"] == "docker-refresh":
                deploy.engine(True)
                return self.reply({"ok":True})
            name, action = data["name"], data["action"]
            if not re.fullmatch("[a-z][a-z0-9-]{0,31}", name):
                raise ValueError("Invalid app name.")
            with LOCK:
                if action in ("create", "deploy") and (name in services or (APPS/name).exists()):
                    raise ValueError("App name is already in use.")
                if action == "deploy":
                    config = deploy.source(data["repo"],data["internal"])
                    account = data.get("github","")
                    if account:
                        if account not in github_auth.snapshot()["accounts"] or config["repo"]=="example":
                            raise ValueError("Choose a connected GitHub account.")
                        config["github"] = account
                    if deploy.engine() != "Ready":
                        raise ValueError("Docker must be running to deploy.")
                    app = deploy.Container(name,config,log)
                    app.save()
                    services[name] = app
                    app.submit("build")
                elif name in services and isinstance(services[name],deploy.Container):
                    if action not in ("build","start","stop","restart"):
                        raise ValueError("Invalid operation")
                    services[name].submit(action)
                elif action == "create":
                    register(name, data["kind"], True)
                app = services[name]
                if isinstance(app,deploy.Container):
                    return self.reply({"ok":True})
                if action in ("stop", "restart"):
                    app.stop()
                if action in ("create", "start", "restart"):
                    app.start()
            self.reply({"ok": True})
        except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
            self.reply({"error": str(exc)}, code=400)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv)>1 else 8787
    tls = nexus_tls.context(owner.home)
    with nexus_tls.DashboardServer(("127.0.0.1", port), Dashboard, tls) as server:
        HOST = f"127.0.0.1:{server.server_port}"
        URL = "https://" + HOST
        APPS.mkdir(exist_ok=True)
        fresh = not any(APPS.glob("*/template.txt"))
        if fresh:
            for name, kind in [("student-portal","site"), ("hello-api","api"), ("time-service","clock")]:
                register(name, kind, True)
        else:
            for file in sorted(APPS.glob("*/template.txt")):
                register(file.parent.name, file.read_text().strip())
        for path in deploy.STORE.glob("*.json"):
            if not re.fullmatch("[a-z][a-z0-9-]{0,31}", path.stem):
                continue
            config = json.loads(path.read_text())
            config.update(deploy.source(config["repo"],config["internal"]))
            if "image" in config and not re.fullmatch("sha256:[0-9a-f]{64}",config["image"]):
                continue
            services[path.stem] = deploy.Container(path.stem,config,log)
        try:
            log("nexus", "Local controller ready")
            if fresh:
                for app in list(services.values())[:2]:
                    app.start()
            print(URL, "— Press Ctrl+C to stop all apps.", flush=True)
            if "--open" in sys.argv:
                webbrowser.open(URL)
            github_auth.update()
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            for app in list(services.values()):
                if isinstance(app, deploy.Container) and app.thread:
                    app.thread.join()
                try:
                    app.stop()
                except (ValueError, OSError) as exc:
                    print("Shutdown error:", exc)
