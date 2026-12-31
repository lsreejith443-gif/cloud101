"""Run a real Cloud 101 lifecycle check with a local Linux Docker engine."""
import tempfile
import time
import uuid
from pathlib import Path
from urllib.request import urlopen

import deploy


def check_page(app):
    if app.state != "Running":
        raise RuntimeError(app.problem or app.state)
    for attempt in range(25):
        try:
            with urlopen(f"http://127.0.0.1:{app.port}/", timeout=2) as page:
                if page.status == 200 and page.read() == (deploy.ROOT / "cloud101-starter/index.html").read_bytes():
                    print("Verified HTTP 200 and exact Cloud 101 content")
                    return
        except OSError:
            pass
        time.sleep(.4)
    raise RuntimeError("Cloud 101 did not return the expected page")


def main():
    if deploy.engine(True) != "Ready":
        raise RuntimeError(deploy.status)
    with tempfile.TemporaryDirectory() as tmp:
        iid = Path(tmp) / "image"
        deploy.command("docker","build","--iidfile",str(iid),str(deploy.ROOT/"cloud101-starter"),timeout=600)
        app = deploy.Container("check-"+uuid.uuid4().hex,dict(repo="example",internal=521,image=iid.read_text().strip()),print)
        app.path = Path(tmp)/"check.json"
        try:
            app.execute("start")
            check_page(app)
            cid = app.cid
            app.execute("stop")
            if app.state != "Stopped" or deploy.command("docker","inspect","--format","{{.State.Running}}",cid) != "false":
                raise RuntimeError("Stop failed")
            app.execute("start")
            check_page(app)
            if not cid or cid != app.cid:
                raise RuntimeError("Start did not reuse the container")
            print("Stop and restart verified with the same ID")
        finally:
            if app.cid:
                deploy.command("docker","rm","-f",app.cid)


if __name__ == "__main__":
    main()
