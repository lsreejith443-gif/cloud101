"""Git Credential Manager owns OAuth and stores credentials outside Nexus."""
import re
import subprocess
import threading

lock = threading.Lock()
status = {"accounts": [], "message": "", "busy": False}


def update(login=False):
    with lock:
        if status["busy"]:
            return
        status.update(busy=True, message="Complete sign-in in your browser." if login else "Checking GitHub accounts…")
    threading.Thread(target=_run, args=(login,), daemon=True).start()


def _run(login):
    accounts = []
    try:
        def gcm(*args):
            return subprocess.run(["git","credential-manager","github",*args],
                                  stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=240 if args[0]=="login" else 20,
                                  text=True, errors="replace", check=True).stdout
        if login:
            gcm("login","--browser")
        accounts = [s.strip() for s in gcm("list","--no-ui").splitlines()
                    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}",s.strip())]
        message = "GitHub accounts available" if accounts else "No GitHub account connected"
    except (OSError,subprocess.SubprocessError) as exc:
        message = "GitHub sign-in failed or cancelled. Check Git Credential Manager and your connection." if login else "Git Credential Manager unavailable"
        if "access is denied" in (getattr(exc,"stderr","") or "").lower():
            message = "Windows denied Git Credential Manager access. Run Nexus from your Windows account."
    with lock:
        status.update(accounts=accounts, message=message, busy=False)


def snapshot():
    with lock:
        return status.copy()
