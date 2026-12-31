# Nexus Cloud V2

Nexus Cloud is a single-owner dashboard for running Python services and experimenting with Docker builds from trusted GitHub repositories. It runs on your own machine. AWS and Kubernetes are future work.

![Two running Python workers, one stopped service and the activity log](docs/dashboard.png)

## Run locally

Clone this repository and open the `nexus-cloud` directory. The Dockerfile at the repository root serves the separate Cloud 101 demo on port 521.

Install the HTTPS dependency with `python -m pip install -r requirements.txt` using the interpreter that runs Nexus. If the launcher already has `cryptography` 42 or newer, skip this step.

Double-click **Start Nexus.cmd** in Windows. Keep that window open. The dashboard opens at https://127.0.0.1:8787. Press Ctrl+C in the terminal to stop all workers and the dashboard. Closing a browser tab leaves the server running.

The launcher uses the bundled Codex Python if available, then falls back to Python on PATH. With Python 3.10+ you can also run `python controller.py 8787 --open`. Change 8787 to 8788 if occupied.

## Dashboard HTTPS

The dashboard, sign-in and API accept TLS 1.2 or newer on loopback only. Use the exact address above. Old HTTP bookmarks will fail. Managed applications and internal health checks still use their own loopback HTTP ports.

The first launch generates a self-signed, server-only certificate for 127.0.0.1 and a private key in the owner's NexusCloud folder under `tls` (or `NEXUS_HOME/tls`). Keep the key private. Nexus does not change browser or Windows trust settings. A fresh browser may show a certificate warning. Do not bypass the warning or enter credentials until you have verified trust.

For a browser-trusted connection, use a certificate issued by a development authority you already trust with the IP subject alternative name 127.0.0.1. Set both variables in PowerShell before starting Nexus. Supply a PEM certificate chain and matching unencrypted PEM key kept outside the repository.

```powershell
$env:NEXUS_TLS_CERT = "C:\certs\nexus.crt"
$env:NEXUS_TLS_KEY = "C:\certs\nexus.key"
python controller.py 8787 --open
```

The generated certificate lasts 90 days. To renew, stop Nexus, move both generated files to a private backup directory, restart and verify the new certificate. Incomplete, expired or mismatched credentials prevent startup. There is no HTTP fallback.

## Sign in

On first launch, claim the local owner account before leaving the server unattended. Use a unique password of 12–256 characters. The salted verifier lives under your Windows profile in AppData/Local/NexusCloud/owner.json. The owner is shared by local copies with that profile. A test instance can set NEXUS_HOME to a separate folder. Sessions are per browser tab, expire after eight hours and end on server restart. Sign out revokes the current session. Apps keep running after sign-out. Authentication protects the dashboard API, not the pages served by the apps. Keep Nexus on loopback.

## GitHub repository authentication

Sign in to the local owner account. Connect GitHub starts Git Credential Manager in your Windows session. Complete the browser steps yourself. Refresh accounts lists saved GitHub usernames without reading passwords into Nexus. A saved username is not proof of current repo permission. Choose the account under Deploy Docker > GitHub repository > Repository access. For anonymous HTTPS clones leave Public selected. Only use trusted repositories. The deployment stores the chosen username, not a GitHub password or access token.

This is separate from dashboard authentication. Signing out of Nexus does not delete shared Windows credentials. Git for Windows with Git Credential Manager is required for private repos.

## First container

[View the deployment form](docs/deploy.png). The screenshot shows the engine access warning in a restricted test session. Local Python controls passed the browser test. [A real Docker test passed on Linux](https://github.com/lsreejith443-gif/cloud101/actions/runs/53013380718). The Windows Docker Desktop start previously timed out even from the Containers screen. The updated startup path still needs verification on that machine.

Nexus now chooses an explicit loopback port before creating a container. For an old, never-started container with an automatic binding, Start preserves the original in Docker and creates a replacement from the saved image. If the CLI times out, Nexus checks the same ID for a delayed start before reporting a failure. Restart the Nexus controller to load the changes, then use Start app. Rebuilding is unnecessary for an existing image.


Install Git for Windows and Docker Desktop with Linux containers, then restart Nexus after Docker Desktop is running. See https://docs.docker.com/desktop/setup/install/windows-install/ for Windows and WSL prerequisites. The engine status refreshes every 15 seconds.

1. Choose Deploy Docker, enter hello-container, keep Bundled sample website and choose Build & run. The first build downloads a Python image. Check Activity logs.
2. Open the arrow on the running app. Edit example/index.html and choose Rebuild from source. A restart reuses the previous image. Rebuilding creates a new one.
3. To deploy your own GitHub project, choose GitHub repository, enter https://github.com/OWNER/REPO and the internal HTTP port. For a starter repository, copy the contents of example/ into the root of a new repository and use port 8080. Git clones the default branch and the card shows its commit prefix. Only use code you trust. Building and running a Dockerfile executes code.
4. Push changes yourself and click Rebuild from source to deploy the latest commit. Rebuild is manual. Nexus does not install webhooks.

The root Dockerfile must start a long-running HTTP service listening on 0.0.0.0. Nexus publishes a random loopback port, limits each running container to one CPU, 512 MB RAM and 128 processes, and mounts no host folders. Build steps have no such limits. Docker status uses a TCP check, not an HTTP content check. Docker app definitions live in .deployments and reference local images. Stop keeps the container and its writable layer. Start reuses that ID and reads the current port. A rebuild replaces the container and discards that layer. Use Check Docker to retry after starting the engine. If engine access is denied, launch Docker Desktop and Start Nexus.cmd from your normal Windows session. Rebuilding may leave older images in Docker Desktop. A failed build leaves an existing container running. A failure after replacing it has no automatic rollback. Use Ctrl+C for clean shutdown. After a forced exit, check Docker Desktop for leftover containers bearing the nexus.app label.

## First Python exercise

1. Start student-portal and click its diagonal arrow to open the site.
2. Open apps/student-portal/index.html in VS Code. Change the heading, save and refresh your site.
3. Select the terminal icon on the app card. Look for the GET request from your browser.
4. Restart the app and compare the process ID (PID) and the port number. Open the new link. Each worker asks Windows for an available port.
5. Create another app with New app. Pick Python JSON API or Time service and open it. The time service returns local time on each refresh.

## How it works

For Python templates, the browser dashboard in web/index.html calls /api on controller.py. The controller starts worker.py with a fixed template, checks /health and captures output. The dashboard polls every two seconds. Running means the health endpoint responded. Logs are held in memory for up to 300 entries. App definitions are stored in apps/<name>/template.txt. Existing apps start stopped after a controller restart. A fresh empty installation creates three examples and starts two.

Static sites serve only index.html. Keep CSS and JavaScript inline. Both API templates are defined in worker.py. Run only your own trusted content. This single-user local learning project has no cloud hosting, multi-user isolation, automatic deployment on push or hosted user accounts.

## Tests

Run `python test_v2.py` for the local Git bundle checkout and simulated Docker lifecycle checks. With a working local Linux Docker engine, run `python check_docker.py` to build the Cloud 101 sample, check HTTP 200 and exact page content before and after a stop/start, and verify container ID reuse. The test removes its own temporary container.

### Browser smoke test

From the project workspace with playwright-core and Chrome installed, set TESTPY to a Python executable and run `node smoke.cjs`. The test uses a temporary copy of the controller, workers and web assets.
