"""One local owner. Session keys live in memory and expire after eight hours."""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

home = Path(os.environ.get("NEXUS_HOME") or Path.home() / "AppData/Local/NexusCloud")
file = home / "owner.json"
sessions = {}
failures = []
lock = threading.Lock()


def authenticate(data):
    with lock:
        now = time.monotonic()
        failures[:] = [t for t in failures if now - t < 60]
        if len(failures) >= 5:
            raise ValueError("Too many attempts. Try again in one minute.")
        user, password = data["username"], data["password"]
        if not isinstance(password, str) or not isinstance(user, str):
            raise ValueError("Invalid credentials.")
        setup = not file.exists()
        if setup != (data["action"] == "setup"):
            raise ValueError("Account status changed. Reload this page.")
        if setup:
            if not re.fullmatch(r"[A-Za-z0-9_-]{3,32}", user) or not 12 <= len(password) <= 256:
                raise ValueError("Use a 3–32 character username and a 12–256 character password.")
            salt = secrets.token_hex(16)
        else:
            record = json.loads(file.read_text())
            salt = record["salt"]
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600000).hex()
        if setup:
            home.mkdir(parents=True, exist_ok=True)
            with file.open("x") as out:
                json.dump(dict(user=user, salt=salt, digest=digest), out)
        elif not hmac.compare_digest(record["digest"], digest) or user != record["user"]:
            failures.append(now)
            raise ValueError("Incorrect username or password.")
        failures.clear()
        key = secrets.token_urlsafe(32)
        sessions[key] = (user, now + 28800)
        return key


def current(key):
    with lock:
        user, expiry = sessions.get(key, (None, 0))
        if expiry <= time.monotonic():
            sessions.pop(key, None)
            return None
        return user
