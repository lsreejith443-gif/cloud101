"""Local Docker Engine and GitHub repositories. No shell or mounted host paths."""
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

if os.name == "nt" and not shutil.which("docker"):
    for base in (Path.home()/"AppData/Local/Programs/DockerDesktop", Path("C:/Program Files/Docker/Docker")):
        folder = base/"resources/bin"
        if (folder/"docker.exe").is_file():
            os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH","")
            break

ROOT = Path(__file__).resolve().parent
STORE = ROOT / ".deployments"
GIT_URL = r"https://github\.com/[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+"
probe_lock = threading.Lock()
last_check = -100
status = "Checking"


class CommandTimeout(ValueError):
    pass


def command(*args, cwd=None, timeout=30):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    try:
        result = subprocess.run(args, cwd=cwd, env=env, capture_output=True,
                                timeout=timeout, text=True, errors="replace",
                                stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise CommandTimeout(f"{args[0]} {args[1]} timed out after {timeout}s. Check Docker Desktop." if args[0]=="docker" else f"{args[0]} timed out after {timeout}s.")
    except FileNotFoundError:
        raise ValueError(f"Install {args[0]} and restart Nexus.")
    if result.returncode:
        raise ValueError((result.stderr or result.stdout or "Command failed").strip()[-480:])
    return result.stdout.strip()


def engine(force=False):
    global status, last_check
    with probe_lock:
        if force or time.monotonic()-last_check > 15:
            status = "Missing"
            if shutil.which("docker"):
                try:
                    endpoint = command("docker","context","inspect","--format","{{.Endpoints.docker.Host}}",timeout=4)
                    if not os.environ.get("DOCKER_HOST", endpoint).startswith(("npipe://","unix://")):
                        status = "Select a local Docker context"
                    elif command("docker","version","--format","{{.Server.Os}}",timeout=5) == "linux":
                        status = "Ready"
                    else:
                        status = "Switch to Linux containers"
                except (ValueError,OSError) as exc:
                    status = "Engine access denied" if "denied" in str(exc).lower() else "Start Docker Desktop"
            last_check = time.monotonic()
        return status


def source(repo, port):
    repo = repo.strip().rstrip("/").removesuffix(".git")
    if repo != "example" and (not re.fullmatch(GIT_URL, repo) or repo.split("/")[-1] in (".","..")):
        raise ValueError("Enter a https://github.com/owner/repository URL.")
    if not 1 <= int(port) <= 65535:
        raise ValueError("Invalid container port.")
    return dict(repo=repo, internal=int(port))


def checkout(repo, dest, account=None):
    options = []
    if account:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}",account):
            raise ValueError("Invalid GitHub username")
        options = ["-c","credential.helper=manager","-c","credential.username="+account,
                   "-c","http.followRedirects=false"]
    command("git",*options,"clone","--depth=1","--no-tags","--",repo,str(dest),timeout=120)
    revision = command("git","rev-parse","HEAD",cwd=dest)
    if not (dest/"Dockerfile").is_file():
        raise ValueError("Missing Dockerfile. Add a file named Dockerfile at the top level of the default branch, then rebuild.")
    shutil.rmtree(dest/".git",onerror=make_writable)
    return revision


def make_writable(func, path, exc):
    os.chmod(path, 0o700)
    func(path)


class Container:
    kind = "docker"

    def __init__(self, name, config, log):
        self.name, self.config, self.log = name, config, log
        self.path = STORE / (name+".json")
        self.state, self.port, self.cid = "Stopped", None, None
        self.cid = config.get("cid")
        if self.cid and not re.fullmatch("[0-9a-f]{64}",self.cid):
            raise ValueError("Invalid saved container ID")
        self.checked = -100
        self.started = 0
        self.thread = None
        self.problem = ""

    def save(self):
        STORE.mkdir(exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.config))
        tmp.replace(self.path)

    def submit(self, action):
        if self.thread and self.thread.is_alive():
            raise ValueError("A deployment operation is already in progress.")
        self.state = {"stop":"Stopping","build":"Building"}.get(action,"Starting")
        self.thread = threading.Thread(target=self.execute,args=(action,))
        self.thread.start()

    def execute(self, action):
        self.problem = ""
        self.stage = "Docker connection"
        try:
            current = engine(True)
            if current != "Ready":
                raise ValueError("Docker unavailable: "+current)
            if self.cid:
                self.sync(migrate=action in ("start","restart"))
            if action == "build" or (action == "start" and not self.config.get("image")):
                self.build()
            if action in ("restart","stop","build"):
                self.stage = "Stopping container"
                self.stop()
            if action=="build" and self.cid:
                command("docker","rm",self.cid)
                self.forget()
            if action != "stop" and not self.port:
                self.stage = "Starting container"
                self.start()
            self.state = "Running" if self.port else "Stopped"
        except (ValueError,OSError) as e:
            self.state = "Running" if self.port else "Failed"
            self.problem = self.stage + " - " + str(e)[:460]
            self.log(self.name,self.problem,"warn")

    def build(self):
        repo = self.config["repo"]
        with tempfile.TemporaryDirectory() as temp:
            folder = ROOT/"example"
            revision = "sample"
            if repo != "example":
                self.stage = "GitHub checkout"
                self.log(self.name,"Cloning "+repo)
                folder = Path(temp)/"repo"
                revision = checkout(repo,folder,self.config.get("github"))
            self.stage = "Docker build"
            self.log(self.name,"Building Docker image - "+revision[:12])
            iid = Path(temp)/"image"
            command("docker","build","--iidfile",str(iid),str(folder),timeout=600)
            image = iid.read_text().strip()
            if not re.fullmatch("sha256:[0-9a-f]{64}",image):
                raise ValueError("Docker did not return an image ID.")
            self.config.update(image=image,revision=revision)
            self.save()
            self.log(self.name,"Built "+image[:19],"ok")

    def forget(self):
        self.cid = self.port = None
        self.config.pop("cid",None)
        self.save()

    def sync(self, migrate=False):
        info = command("docker","ps","-a","--no-trunc","--filter","id="+self.cid,
                       "--filter","label=nexus.app="+self.name,"--format","{{.ID}} {{.State}}",timeout=5)
        if not info:
            self.forget()
            return
        cid, state = info.split()
        if cid != self.cid:
            raise ValueError("Unexpected container identity")
        if migrate and state == "created" and not self.config.get("host_port") and self.config.get("image"):
            # Only migrate a never-started container. Preserve its original ID in Docker.
            details = command("docker","inspect","--type","container","--format",
                              "{{.Image}} {{json .HostConfig.PortBindings}}",self.cid,timeout=5)
            image, _, bindings = details.partition(" ")
            legacy = {str(self.config["internal"])+"/tcp":[{"HostIp":"127.0.0.1","HostPort":""}]}
            if image == self.config["image"] and json.loads(bindings) == legacy:
                self.log(self.name,"Preserving unstarted container "+self.cid[:12]+" and switching to an explicit port.")
                self.forget()
                return
        if state != "running":
            self.port = None
        elif not self.port:
            self.attach()
            self.problem = ""

    def pending_container(self, port):
        """Recover an unstarted Nexus container left by an interrupted create."""
        if not self.config.get("host_port"):
            return None
        ids = command("docker","ps","-a","--no-trunc","--filter","status=created",
                      "--filter","label=nexus.app="+self.name,"--format","{{.ID}}")
        for cid in ids.splitlines():
            if not re.fullmatch("[a-f0-9]{64}",cid):
                continue
            details = command("docker","inspect","--type","container","--format",
                              "{{.Image}} {{json .HostConfig.PortBindings}}",cid)
            image, _, bindings = details.partition(" ")
            if image != self.config["image"]:
                continue
            mapping = json.loads(bindings)
            if mapping == {port+"/tcp":[{"HostIp":"127.0.0.1","HostPort":str(self.config["host_port"])}]}:
                self.log(self.name,"Recovered previously created container "+cid[:12])
                return cid

    def start(self):
        if not self.cid:
            self.stage = "Checking for unfinished containers"
            port = str(self.config["internal"])
            cid = self.pending_container(port)
            if not cid:
                self.stage = "Creating container"
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1",0))
                    host_port = sock.getsockname()[1]
                self.config["host_port"] = host_port
                self.save()
                cid = command("docker","create","--memory=512m","--cpus=1",
                              "--pids-limit=128","--security-opt=no-new-privileges",
                              "--label","nexus.app="+self.name,"--publish",f"127.0.0.1:{host_port}:{port}",
                              self.config["image"],timeout=60)
            if not re.fullmatch("[a-f0-9]{64}",cid):
                raise ValueError("Invalid container ID from Docker.")
            self.cid = cid
            self.config["cid"] = self.cid
            self.save()
        self.stage = "Starting container"
        self.log(self.name,"Starting saved container "+self.cid[:12])
        try:
            command("docker","start",self.cid,timeout=60)
        except CommandTimeout as exc:
            self.stage = "Checking delayed start"
            self.log(self.name,str(exc)+" Checking the same container.","warn")
            for delay in (0,2,4):
                time.sleep(delay)
                try:
                    self.sync()
                except (ValueError,OSError):
                    continue
                if self.port:
                    return
                if not self.cid:
                    break
            raise ValueError("Docker did not confirm startup. Check Docker Desktop > Containers. If Start also hangs there, restart Docker Desktop, then retry Start in Nexus.") from exc
        self.stage = "Reading published port"
        self.attach()

    def attach(self):
        port = str(self.config["internal"])
        try:
            mapping = command("docker","port",self.cid,port+"/tcp",timeout=5)
            match = re.fullmatch(r"127\.0\.0\.1:([0-9]{1,5})",mapping)
            if not match or not 1 <= int(match[1]) <= 65535:
                raise ValueError("Invalid local binding")
            self.port = int(match[1])
        except (ValueError,IndexError,OSError):
            raise ValueError("No published port. Inspect this container in Docker Desktop.")
        self.started = time.monotonic()
        self.log(self.name,f"Container {self.cid[:12]} on 127.0.0.1:{self.port}","ok")
        threading.Thread(target=self.follow,args=(self.cid,),daemon=True).start()

    def follow(self, cid):
        with subprocess.Popen(["docker","logs","--follow","--tail","40",cid],
                              stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                              text=True,errors="replace") as p:
            for line in p.stdout:
                self.log(self.name,line.rstrip())

    def stop(self):
        if self.cid and self.port:
            try:
                command("docker","stop","--time","5",self.cid)
            except ValueError as e:
                if "no such container" not in str(e).lower():
                    raise
                self.forget()
            self.port = None
            self.log(self.name,"Container stopped")

    def snapshot(self):
        active = self.thread and self.thread.is_alive()
        if self.cid and not active and status=="Ready" and time.monotonic()-self.checked>8:
            self.checked = time.monotonic()
            try:
                self.sync()
                self.state = "Running" if self.port else "Stopped"
            except (ValueError,OSError):
                self.state = "Unavailable"
        state = self.state
        if state == "Running" and self.port:
            try:
                with socket.create_connection(("127.0.0.1",self.port),timeout=.35):
                    pass
            except OSError:
                state = "Unreachable"
        return dict(name=self.name,kind=self.kind,state=state,port=self.port,problem=self.problem,
                    uptime=int(time.monotonic()-self.started) if self.port else 0,
                    pid=(self.cid or "")[:8],repo=self.config["repo"],
                    revision=self.config.get("revision","")[:10],github=self.config.get("github",""))
