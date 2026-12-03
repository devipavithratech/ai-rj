# Arffy AI-RJ — Comprehensive Developer Setup & Run Guide

Welcome to **Arffy AI-RJ**, the autonomous 24×7 AI Radio Jockey station. This guide walks you through every step from cloning the repository to setting up the local toolchain, configuring environment variables, running the station via the unified `./airj` CLI, listening to the live stream, testing, and debugging.

---

## 1. Repository Information & Layout

- **GitLab Repository URL**:  
  `https://gitlab.arffys.com/arffy-products/arffy-ai-rj`

- **Clone Command**:
  ```bash
  git clone https://gitlab.arffys.com/arffy-products/arffy-ai-rj.git
  cd arffy-ai-rj
  ```

### Directory Structure

```text
arffy-ai-rj/
├── airj                                   # Unified POSIX Bash CLI (Linux / macOS / Git Bash)
├── airj.ps1                               # Unified PowerShell CLI (Windows native)
├── airj.cmd                               # Windows CMD trampoline (Command Prompt)
├── configs/
│   ├── local.env.example                  # Environment configuration template
│   └── local.env                          # Local overrides (gitignored)
├── scripts/
│   ├── _airj_lib.sh                       # Shared CLI formatting & port check library
│   ├── service-names.txt                  # Service & port registry
│   └── .run/                              # Runtime process IDs & logs (gitignored)
├── docs/                                  # Project documentation
│   ├── developer-guide/
│   │   ├── SETUP.md                       # This developer onboarding & run guide
│   │   └── DEVELOPER_GUIDE.md             # Architecture, module map, segment flow, extending, testing
│   ├── technologies/
│   │   ├── TECHNOLOGIES.md                # MCP, RAG, Google ADK & Models technical deep dive
│   │   └── TECHNOLOGIES.pdf               # Printable PDF version with diagrams
│   ├── presentation/
│   │   └── ai_rj_technologies_presentation.pptx # Technical presentation deck
│   ├── user-guide/
│   │   ├── USER_GUIDE.md                  # Listener, producer & admin-console guide with UI screenshots
│   │   └── screenshots/                   # Visual screenshots for end-users
│   ├── tasks/
│   │   ├── engineering_task.md            # Engineering task breakdown (ENG-xxx IDs)
│   │   ├── progress.md                    # Per-task progress tracker
│   │   └── remaining_tasks_root_causes.md # Why the remaining tasks are not complete
│   ├── architecture/
│   │   ├── AI_MULTI_AGENT_BOILERPLATE.md  # Reusable multi-agent boilerplate architecture guide
│   │   ├── AUDIO_STREAMING.md             # Broadcasting chain: Liquidsoap, Icecast, HLS, player
│   │   ├── SINGLE_SONG_DUCKING_POC.md     # Reference audio ducking PoC notes
│   │   └── STATION_ORCHESTRATOR_POC.md    # Reference station orchestrator notes
│   ├── skills/
│   │   ├── AI_Agentic_Product_Skills_Hiring_Matrix.md # Enterprise AI agentic skills matrix
│   │   └── AI_RJ_Skills_Hiring_Matrix.md              # Domain-specific audio/radio skills matrix
│   └── plan/
│       ├── AI_Radio_Jockey_Implementation_Plan.md
│       └── AI_Radio_Jockey_Implementation_Plan.pdf
├── ai-rj-poc-implementation-assets/
│   └── architecture/
│       └── station-orchestrator-poc/
│           └── ai_rj_station/             # Station core implementation
│               ├── docker-compose.yml     # Compose project "ai-rj": 7 core services + ops/logs/storage/ha profiles
│               ├── .env.example           # Every station setting (copy to .env)
│               ├── orchestrator/          # Python scheduler, ADK multi-agent, MCP servers
│               │   └── adk/core/          # Generic reusable boilerplate core (agents, MCP, RAG, guardrails)
│               ├── api/                   # FastAPI backend (public + admin API, /metrics, SSE/WebSocket)
│               ├── content/               # Programs, personas, clocks, voices, lexicon, guardrail lists (YAML)
│               ├── liquidsoap/            # Playout engine config (station.liq, targets Liquidsoap 2.2.4)
│               ├── icecast/               # Icecast streaming server Dockerfile & template
│               ├── data/                  # Music library, safe audio, and runtime state
│               ├── ops/                   # Prometheus, Grafana, Alertmanager, Loki, nginx image, WAF/Vault overlays, check_configs.sh
│               ├── tests/                 # Automated test suites (409 tests: 400 pass, 9 skip without optional services)
│               ├── tools/                 # Soak, load test, tone score, distribution kit, evaluation tools
│               ├── realtime/              # Call-in voice agent: streaming ASR/LLM/TTS, delay line, consent
│               ├── docs/                  # Runbooks, decision records, distribution guide, reports/ (run evidence)
│               ├── k8s/                   # Kubernetes production manifests
│               └── web/                   # React + Vite web app: listener player (/) + admin console (/admin.html)
└── README.md                              # Repository overview
```

---

## 2. Prerequisites & Toolchain Setup

### 2.1 Supported operating systems

The station itself (Liquidsoap, Icecast, Postgres, Redis, API, web edge) always runs as **Linux containers**, so any OS that runs Docker can run the full stack. The host OS only matters for the Python tools, tests and the `./airj` CLI.

| OS | Versions | CPU | Run `airj` with | Docker | Status |
|---|---|---|---|---|---|
| **Windows** | 10 22H2 or 11, with WSL2 | x86-64 | Git Bash (`./airj`), PowerShell 5.1+ (`.\airj.ps1`) or Command Prompt (`airj`) | Docker Desktop 4.x (WSL2 backend) | Tested by the team (Windows 11 Pro) |
| **Windows + WSL2 Ubuntu** | Ubuntu 22.04 / 24.04 inside WSL2 | x86-64 | Ubuntu shell (`./airj`), follow the Linux steps | Docker Desktop WSL integration or Docker Engine in WSL | Expected to work |
| **macOS** | 13 Ventura or newer | Apple Silicon (M1–M4) and Intel | Terminal (`./airj`) | Docker Desktop 4.x | Expected to work. Every image has a native `linux/arm64` build (`savonet/liquidsoap:v2.2.4`, `pgvector/pgvector:pg16`, `python:3.12-slim`, `debian:12-slim`, ...), so no emulation is needed |
| **Linux** | Ubuntu 22.04 / 24.04 LTS, Debian 12; Fedora 39+ and RHEL 9 with the equivalent packages | x86-64 and arm64 | Any bash shell (`./airj`) | Docker Engine 24+ with the Compose v2 plugin, or Docker Desktop for Linux | Expected to work (same base as the production VM, `scripts/provision_vm.sh`) |

**Tool versions (all OSes):**

| Tool | Recommended version | Needed for |
|---|---|---|
| Python | 3.10, 3.11 or 3.12 (the containers use 3.12) | `./airj build`, `./airj test`, `./airj run`, tools in `ai_rj_station/tools/` |
| ffmpeg + ffprobe | 5.x or newer, on `PATH` | Every audio step outside Docker: decoding, voice FX, ducking, loudness, QA, tests |
| Docker + Compose v2 | Docker 24+, `docker compose` (not the old `docker-compose`) | `./airj start` (the full station) |
| Git | 2.30+ | Cloning; Git Bash on Windows |
| Node.js | 20 LTS or 22 LTS | Only `./airj web` (UI development). The production web image builds with Node 22 inside Docker |
| bash | 3.2+ (macOS default is fine) | `./airj`, `ops/check_configs.sh` |

Docker images are built inside the containers, so the host Python/ffmpeg versions never affect the running station. Without Docker you can still run the tests and the orchestrator natively (Option B in Step 5).

### 2.2 Windows 10 / 11

1. **WSL2** (needed by Docker Desktop). In an administrator PowerShell: `wsl --install`, then reboot.
2. **Docker Desktop**: install from [docker.com](https://www.docker.com/products/docker-desktop/), keep "Use WSL 2 based engine" checked, and start it until the tray icon says **Engine running**.
3. **Git for Windows** from [git-scm.com](https://git-scm.com/). It installs **Git Bash**, which runs `./airj`. Before cloning, enable long paths, because some paths in this repo (for example `.../ai_rj_station/web/node_modules/...`) pass the 260-character Windows limit:
   ```powershell
   git config --global core.longpaths true
   ```
   Clone close to the drive root (for example `C:\src\arffy-ai-rj`) for the same reason.
4. **Python 3.10–3.12** from [python.org](https://www.python.org/downloads/windows/) (check **Add python.exe to PATH**) or `winget install Python.Python.3.12`. If `python` opens the Microsoft Store instead, turn off the `python.exe` / `python3.exe` aliases in **Settings → Apps → Advanced app settings → App execution aliases**.
5. **ffmpeg**: `winget install Gyan.FFmpeg` (or `choco install ffmpeg`). Open a **new** terminal afterwards so `PATH` is refreshed, then check `ffmpeg -version` and `ffprobe -version`.
6. **Node.js** (only for `./airj web`): `winget install OpenJS.NodeJS.LTS`.
7. **PowerShell execution policy**: `airj.cmd` already bypasses it. To run `.\airj.ps1` directly, allow local scripts once:
   ```powershell
   Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
   ```

Line endings: the repository's `.gitattributes` keeps shell scripts, `station.liq` and Dockerfiles in LF even when Git is set to `core.autocrlf=true` (the Git for Windows default). Do not convert them to CRLF in your editor, or the Icecast container and `./airj` fail (see Troubleshooting §11).

### 2.3 macOS 13+ (Apple Silicon or Intel)

1. **Homebrew** from [brew.sh](https://brew.sh/), then:
   ```bash
   brew install python@3.12 ffmpeg git node
   ```
2. **Docker Desktop for Mac**: pick the **Apple chip** or **Intel chip** download to match your Mac, start it once and accept the privileged-helper prompt (it lets Docker publish port 80). If `./airj start` finds the engine stopped, it opens Docker Desktop for you.
3. Use `python3` (macOS has no `python` command unless you add one). The system bash 3.2 is enough for `./airj`.
4. If port 80 cannot be published on your Mac, set `WEB_PORT=8081` in `configs/local.env` and open `http://localhost:8081/`.

### 2.4 Linux (Ubuntu / Debian; Fedora / RHEL)

1. **Base tools**:
   ```bash
   # Ubuntu 22.04/24.04, Debian 12
   sudo apt update && sudo apt install -y git python3 python3-venv python3-pip ffmpeg curl
   # Fedora 39+ (ffmpeg comes from RPM Fusion; RHEL 9 also needs EPEL)
   sudo dnf install -y git python3 python3-pip ffmpeg curl
   ```
   `python3-venv` is required on Debian/Ubuntu, otherwise `./airj build` cannot create the virtual environment.
2. **Docker Engine + Compose v2**: install from Docker's own repository ([docs.docker.com/engine/install](https://docs.docker.com/engine/install/)), which provides `docker-ce` and `docker-compose-plugin`. The distribution's `docker.io` package works too, but on Ubuntu 22.04 it has no Compose v2 plugin; on 24.04 add `docker-compose-v2`. Check with `docker compose version`.
3. **Run Docker without sudo** (otherwise every `./airj` command fails with `permission denied ... docker.sock`):
   ```bash
   sudo usermod -aG docker "$USER"   # then log out and back in
   sudo systemctl enable --now docker
   ```
4. **Node.js 20/22** (only for `./airj web`): the distribution packages are often older, so use [NodeSource](https://github.com/nodesource/distributions) or `nvm install --lts`.
5. Port 80 is published by the Docker daemon, so no root is needed for the web edge. If something else already uses 80 (Apache, nginx), set `WEB_PORT=8081`.

### 2.5 Python commands on each OS

The guide writes `python`. Use the command for your OS:

| | Windows | macOS / Linux |
|---|---|---|
| Interpreter | `python` (or `py -3.12`) | `python3` |
| Activate the venv that `./airj build` creates | PowerShell: `.\venv\Scripts\Activate.ps1` · Git Bash: `source venv/Scripts/activate` | `source venv/bin/activate` |

`./airj` finds the venv on its own; activate it only when you run `python tools/...` or `pytest` directly.

---

## 3. The Unified `./airj` Product CLI

Following the standardized Arffy product ecosystem (`./hrms`, `./hms`, `./fowms`, `./hrsaas`), `arffy-ai-rj` provides a unified cross-platform command-line interface:

- **Linux / macOS / Git Bash**: `./airj <command>`
- **Windows PowerShell**: `.\airj.ps1 <command>`
- **Windows Command Prompt**: `airj <command>`

### Available Commands

| Command | Description |
|---|---|
| `clean` | Deletes `__pycache__`, `.pytest_cache`, and temporary audio build artifacts |
| `clean-sweep` | Nuclear clean: wipes `venv/`, all caches, and runtime process files |
| `clean-logs` | Wipes runtime logs (`scripts/.run/logs/`) and PID records (`scripts/.run/pids/`) |
| `build` | Sets up Python virtual environment and installs all dependencies |
| `start` | Checks that the station ports are free, then launches the complete station in the background via Docker Compose (`docker compose up -d --build`). Without Docker it starts the orchestrator natively |
| `run` | Runs the station orchestrator in the foreground for live debugging |
| `stop` | Runs `docker compose down` for the `ai-rj` project and stops background processes |
| `restart` | Restarts all background services |
| `status` | Shows `docker compose ps`, background PIDs, and the live `data/status.json` (buffer, now playing, rundown) |
| `test` | Executes the complete Pytest suite (unit, integration, and DSP tests); extra arguments go to pytest |
| `deploy` | `deploy` (compose, default) rebuilds and starts the stack; `deploy k8s` runs `kubectl apply -k k8s/` |
| `web [dev\|build\|preview]` | React web app: hot-reload dev server (default), production build into `web/dist`, or serve that build. Port 3000, or `AIRJ_WEB_PORT` |
| `help` | Displays command usage and available options |

Every command ends with an **AI-RJ COMMAND STATUS REPORT** block (command, SUCCESS/FAILED, exit code, start/finish time, duration).

---

## 4. Step-by-Step Setup Guide

### Step 1: Clone the Repository
```bash
git clone https://gitlab.arffys.com/arffy-products/arffy-ai-rj.git
cd arffy-ai-rj
```

### Step 2: Configure Environment (`configs/local.env` or `.env`)
Copy the environment template:
- On Linux / macOS / Git Bash:
  ```bash
  cp configs/local.env.example configs/local.env
  ```
- On Windows PowerShell:
  ```powershell
  Copy-Item configs\local.env.example configs\local.env
  ```

**Where settings come from.** `./airj` loads the first file it finds: `configs/local.env`, then `ai_rj_station/.env`, then `./.env`. Docker Compose also reads `ai_rj_station/.env` on its own. For the full list of station settings (admin token, ports, Postgres, harbor, AAC/HLS, guardrails), see `ai_rj_station/.env.example`. Copy it to `ai_rj_station/.env` when you need more than the basics below.

#### Selecting Your AI Engine:
The default `LLM=auto` uses Claude when `ANTHROPIC_API_KEY` is set, and the offline template writer otherwise. You can also pick a mode explicitly:

1. **Offline Template Mode (Zero API Key Needed)**:
   ```ini
   LLM=template
   ```
   Uses deterministic script generation with dynamic time/weather/track variables. Ideal for fast local development without internet or API keys.

2. **Google ADK Multi-Agent Mode (Recommended for Advanced AI)**:
   ```ini
   LLM=adk
   GOOGLE_API_KEY=your_google_api_key_hereyour_gemini_api_key_here
   ADK_MODEL=gemini-flash-latest
   ```
   Spawns the Google ADK multi-agent pipeline (`dj_agent`, `break_agent`, `moderation_agent`, `station_supervisor`) connected to MCP servers and RAG store.

3. **Anthropic Claude Mode**:
   ```ini
   LLM=anthropic
   ANTHROPIC_API_KEY=your_anthropic_api_key_hereyour_anthropic_api_key_here
   RJ_LLM_MODEL=claude-opus-5-5
   ```
   `claude-opus-5-5` is the compose default. `configs/local.env.example` still contains an older model ID, so set `RJ_LLM_MODEL` explicitly (or delete the line) after copying it.

#### Station Persona & Voice:
```ini
TZ=Asia/Kolkata
TTS_VOICE=en-IN-NeerjaNeural
WEATHER_TEXT=29 degrees and partly cloudy
TARGET_BUFFER_S=600
CLOCK_SOURCE=auto            # auto/yaml: clocks from content/clocks/; pattern: use CLOCK_PATTERN
CLOCK_PATTERN=link,plain,break,plain,plain
```

#### Ports & Admin Access:
```ini
WEB_PORT=80                  # nginx web edge (player, admin, /api, /hls) published by compose
AIRJ_WEB_PORT=3000           # Vite dev/preview server used by ./airj web
ADMIN_TOKEN=change-me        # break-glass admin login (compose default: dev-admin-token-change-me)
ADMIN_TOKEN_ENABLED=1        # 0 once named admin accounts exist (./airj admin create ...)
```
Icecast (`8000`) and the API (`127.0.0.1:8080`) use fixed ports in `docker-compose.yml`.

---

### Step 3: Build the Environment
Initialize the virtual environment and install all dependencies:

- **Windows PowerShell**:
  ```powershell
  .\airj.ps1 build
  ```
- **Linux / macOS**:
  ```bash
  ./airj build
  ```

This automatically upgrades `pip`, installs `requirements.txt` (including `google-adk`, `mcp`, `pydantic`, `edge-tts`, `pytest`), and ensures the demo FLAC music library is seeded.

---

### Step 4: Run Automated Tests
Verify that the pipeline, ducking math, and agent toolsets pass on your machine:

- **Windows PowerShell**:
  ```powershell
  .\airj.ps1 test
  ```
- **Linux / macOS**:
  ```bash
  ./airj test
  ```

You should see **400 passed, 9 skipped** (about 4 minutes). The skipped tests need optional services:

| Skipped test | Enable with |
|---|---|
| Postgres migrations / Store (`tests/test_models_postgres.py`) | `AIRJ_TEST_PG_URL=postgresql+psycopg://user:pass@localhost:5432/postgres` (creates and drops its own database) |
| Arq render-queue round trip (`tests/test_worker.py`) | `pip install arq` and `AIRJ_TEST_REDIS_URL=redis://localhost:6379/0` |
| Real-LLM prompt regression | `RUN_LLM_REGRESSION=1` (Claude, needs `ANTHROPIC_API_KEY`) or `RUN_LLM_REGRESSION=ollama` (local Ollama, `OLLAMA_MODEL`) |

Run a single file with `./airj test tests/test_api.py`. `tests/test_tools.py::LoadTestTests` measures throughput and can be slow on a busy machine; re-run it on its own before treating a failure as a regression.

---

### Step 5: Start the 24×7 Live Station

#### Option A: Run via Docker Compose (Recommended for Full Streaming)
Docker Compose starts the core station in the background as compose project **`ai-rj`** (containers are named `ai-rj-<service>-1`):

| Service | Port (host) | Role |
|---|---|---|
| `icecast` | `8000` | Listener streams `/live.mp3` and `/live.aac` |
| `liquidsoap` | `127.0.0.1:8005` (harbor) | Playout engine (Liquidsoap 2.2.4): queue, urgent queue, safe fallback, HLS output |
| `orchestrator` | — | Scheduler that keeps the 10-minute lookahead buffer full |
| `postgres` | — | PostgreSQL 16 with pgvector (`pgvector/pgvector:pg16`): segments, requests, play log, audit, embeddings. WAL archiving for point-in-time restore |
| `redis` | — | Redis 7 (now-playing fan-out) |
| `api` | `127.0.0.1:8080` | FastAPI backend (`/api/...`, `/docs`, `/metrics`) |
| `web` | `${WEB_PORT:-80}` | nginx: React player + admin console, proxies `/api`, `/ws`, `/live.mp3`, serves `/hls` |

(`volume-init` is a one-shot helper that prepares the shared volumes and then exits.)

The database schema is migrated automatically: the orchestrator and API run `alembic upgrade head` on start (`DB_AUTO_MIGRATE`).

Optional profiles (run from `ai_rj_station/`):

| Profile | Adds |
|---|---|
| `--profile ops` | Prometheus, Grafana (`127.0.0.1:3000`), Alertmanager, Pushgateway, blackbox, listener probe, backups |
| `--profile logs` | Loki + promtail |
| `--profile storage` | MinIO (S3-compatible object storage) |
| `--profile ha` | Standby Liquidsoap feeding Icecast's fallback mount |
| `--profile worker` | Arq render worker (set `RENDER_MODE=queue` on the orchestrator) |
| `--profile restore` | One-shot `pitr-restore`: `docker compose --profile restore run --rm pitr-restore /backups/<ts> --db --target-time '<T>' --yes` |

Optional overlays in `ops/compose/` are added with an extra `-f`:
- `docker-compose.secrets.yml`: Docker secrets.
- `docker-compose.waf.yml`: ModSecurity + OWASP CRS in front of the web edge.
- `docker-compose.vault.yml`: a dev HashiCorp Vault.

Example: `docker compose -f docker-compose.yml -f ops/compose/docker-compose.waf.yml up -d`.

Execute via the unified CLI:
- **Linux / macOS / Git Bash**:
  ```bash
  ./airj start
  ```
- **Windows PowerShell**:
  ```powershell
  .\airj.ps1 start
  ```

> [!IMPORTANT]
> **Windows Docker Desktop Requirement**:  
> On Windows, Docker Desktop must be running because Liquidsoap runs inside a Linux container via the WSL2 engine.
> - If Docker Desktop is closed, `./airj start` will automatically trigger `Docker Desktop.exe` to launch in the background.
> - Wait approximately 20–30 seconds for the Docker icon in the Windows taskbar to indicate **"Engine running"**, then re-run `./airj start`.
>
> **macOS**: `./airj start` opens Docker Desktop (`open -a Docker`) if the engine is stopped; wait for the menu-bar whale to say it is running, then re-run.
> **Linux**: `./airj start` tells you to run `sudo systemctl start docker`, or to join the `docker` group when the socket refuses your user (Troubleshooting §13).

> [!NOTE]
> **Port pre-flight check**: Before `docker compose up`, `./airj start` checks host ports `8000`, `8080` and `WEB_PORT` (default `80`). If containers from **another** compose project already hold them, it stops with `Station ports are held by containers outside the 'ai-rj' compose project`. Without this check, `up` would fail halfway with "port is already allocated". See [Troubleshooting §6](#6-station-ports-are-held-by-containers-outside-the-ai-rj-compose-project).

Once it is up:
- Player: **`http://localhost/`** · Admin console: **`http://localhost/admin.html`** (first create
  an account: `./airj admin create --email you@example.com --name "Your Name"`, then sign in with it;
  `ADMIN_TOKEN` is the emergency fallback)
- Direct stream: **`http://localhost:8000/live.mp3`**
- API docs: **`http://localhost:8080/docs`**

#### Option B: Run Standalone / Offline (Zero Docker Required)
If you do not have Docker Desktop running, or wish to test and debug pipeline components directly:

1. **Execute Complete Automated Test Suite (400 passed, 9 skipped)**:
   ```bash
   ./airj test
   ```
   *(On Windows PowerShell: `.\airj.ps1 test`)*

2. **Generate Single-Song Voiceover & Ducking Demo**:
   Renders a complete test track with AI RJ voiceover ducked over the instrumental intro into FLAC and MP3:
   ```bash
   python ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station/orchestrator/rj_poc.py demo
   ```

3. **Run Pipeline Self-Test Suite (18 Assertions)**:
   ```bash
   python ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station/orchestrator/rj_poc.py selftest
   ```

4. **Run Live Orchestrator in Foreground**:
   ```bash
   ./airj run orchestrator
   ```

---

### Step 6: Monitor Station Status & Health
Check the real-time buffer, currently playing track, and scheduled slots:

- **Linux / macOS / Git Bash**:
  ```bash
  ./airj status
  ```
- **Windows PowerShell**:
  ```powershell
  .\airj.ps1 status
  ```

You will see:
- `docker compose ps` for every station container, plus any natively started background processes and their PIDs
- Real-time buffer telemetry from `data/status.json` (e.g. `buffered_s: 612.0 / target: 600.0`)
- Now playing track and artist
- Lookahead queue and the 30-minute `rundown` of upcoming slots
- The standard command status report (duration and exit code)

---

### Step 7: Launch the Web Radio Player
The web app (listener player + admin console) is a **React + Vite** project in `ai_rj_station/web/`.
With `./airj start` it is already built and served by nginx at **`http://localhost/`**. For UI development, run the
Vite dev server (needs **Node.js 20+**; dependencies are installed on first run). It proxies `/api` to the API (:8080)
and `/live.mp3` to Icecast (:8000):

- **Linux / macOS / Git Bash**:
  ```bash
  ./airj web
  ```
- **Windows PowerShell**:
  ```powershell
  .\airj.ps1 web
  ```

Then open your browser to:
👉 **`http://localhost:3000/`** (player) and **`http://localhost:3000/admin.html`** (admin console)

Other modes: `./airj web build` (production build into `web/dist`) and `./airj web preview` (serve that build on :3000).
`http://localhost:3000/player.html` still works; it redirects to the player.

- **Port**: set `AIRJ_WEB_PORT` to move the dev/preview server, e.g. `AIRJ_WEB_PORT=3001 ./airj web` (PowerShell: `$env:AIRJ_WEB_PORT=3001; .\airj.ps1 web`). Before starting, `./airj web` checks that the port is free and exits with `port 3000 is already in use` if it is not. Grafana in the `ops` profile also uses 3000.
- **Proxy targets**: `AIRJ_API_URL` (default `http://localhost:8080`) and `AIRJ_ICECAST_URL` (default `http://localhost:8000`). Put overrides in `web/.env.local` (template: `web/.env.example`).
- HLS is only served by nginx, so under the dev server the player falls back to MP3. That is expected.
- Code layout (player hooks, admin tabs, PWA, caching): see `ai_rj_station/web/README.md`.

---

### Step 8: Inject Live Listener Dedications
The normal path is the player's **Send a request or dedication** form (`POST /api/requests`). Requests arrive as `pending` and must be approved in **Admin Console → Requests** before they air.

To skip moderation in a local test, append a pre-approved line to the legacy request file instead:

- **Linux / macOS / Git Bash**:
  ```bash
  echo '{"name":"Pavithra","message":"Happy celebrations team!","status":"approved"}' >> ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station/data/requests.jsonl
  ```
- **Windows PowerShell**:
  ```powershell
  Add-Content ai-rj-poc-implementation-assets\architecture\station-orchestrator-poc\ai_rj_station\data\requests.jsonl '{"name":"Pavithra","message":"Happy celebrations team!","status":"approved"}'
  ```

---

### Step 9: Stopping the Station
When you are done testing:

- **Linux / macOS / Git Bash**:
  ```bash
  ./airj stop
  ```
- **Windows PowerShell**:
  ```powershell
  .\airj.ps1 stop
  ```

`stop` brings down only the `ai-rj` compose project. A stack started under another project name (see Troubleshooting §6) must be stopped with `docker compose -p <name> down`.

---

## 5. Developer Notes

For the architecture, module map and how to add segment kinds, engines or admin actions, see [DEVELOPER_GUIDE.md](DEVELOPER_GUIDE.md).

### Optional features and their settings
Each of these is off, or uses a local default, until you set it. All are documented in `ai_rj_station/.env.example`.

| Feature | Settings |
|---|---|
| Audio QA gate (failing segments never air) | `AUDIO_QA_GATE=1` (default; `0` only logs) |
| Rendered-voice cache | `TTS_CACHE=1`, `TTS_CACHE_DAYS=14`, `TTS_CACHE_MB=500` |
| Voice tiers | `tiers`, `tier_by_kind`, `tier_by_program` in `content/voices.yaml` |
| Out-of-process rendering | `RENDER_MODE=queue`, `RENDER_QUEUE`, `RENDER_TIMEOUT_S`, `RENDER_QUEUE_FALLBACK` + `--profile worker` |
| Object storage (S3/MinIO) | `STORAGE_BACKEND=s3`, `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_ACCESS_KEY_ID[_FILE]`, `S3_SECRET_ACCESS_KEY[_FILE]`. Ingest can upload (`ingest.py --upload`), and the station publishes every rendered segment before queuing it; `STORAGE_CACHE_MAX_MB` caps the local cache |
| Vault secrets | `VAULT_ADDR` with `VAULT_TOKEN`, `VAULT_ROLE_ID`/`VAULT_SECRET_ID` or `VAULT_K8S_ROLE`; `VAULT_SECRET_PATH`; `VAULT_REQUIRED=1` to fail closed |
| Error tracking | `SENTRY_DSN`, `SENTRY_DSN_WEB`, `SENTRY_ENVIRONMENT` |
| Directory listing / playlists | `PUBLIC_URL`, `ICECAST_YP=1`, `ICECAST_STREAM_NAME/DESCRIPTION/GENRE/URL`; `python tools/distribution.py` (see `ai_rj_station/docs/distribution.md`) |
| News at :00/:30 | `enabled: true` in `content/news_sources.yaml` (off by default for FM compliance) |
| Listener data retention | `PURGE_LISTENER_DATA_DAYS` (default 30), `CONSENT_AUDIO_DIR` |

### Verification tools
```bash
cd ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station
python tools/soak.py --render --hours 1                    # 1 h of air through the real rendering pipeline (telnet stand-in)
python tools/soak.py --simulate 24                         # 24 h station loop with a fake renderer
python realtime/latency.py --tts-bench                     # streaming TTS time-to-first-audio
python realtime/latency.py --real --llm ollama:llama3.2:1b # voice-to-voice latency with real vendors
```
Reports go to `ai_rj_station/docs/reports/`, which also holds the 2026-10-08 live-stack verification.

### Database migrations
To upgrade a database by hand: `cd ai_rj_station/orchestrator && alembic upgrade head`. New columns go in `models/db.py` plus a new revision in `models/migrations/versions/` (see Developer Guide §5).

### Changing `station.liq`
`station.liq` is pinned to **Liquidsoap 2.2.4** (`savonet/liquidsoap:v2.2.4`). Validate every change with the real binary before committing:
```bash
cd ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station
./ops/check_configs.sh                     # station.liq, Icecast, k8s ConfigMap sync, compose + overlays, Prometheus, Alertmanager, nginx, kustomize, WAF
CHECKS=liquidsoap ./ops/check_configs.sh   # run a subset
```
Two 2.2.x rules that have caught us before:
- Use `+` for float arithmetic. The `+.` operator does not exist (e.g. `max=delay_s + 3.`).
- In `output.icecast`, ICY metadata is the boolean `send_icy_metadata=true`, not `icy_metadata="true"`.

It prints PASS, FAIL or SKIP for each check and exits 1 on any failure. Expected today: 20 PASS and 1 SKIP. The skip is the secrets overlay when `./secrets/` does not exist.

After editing `liquidsoap/` or other files mirrored into `k8s/` ConfigMaps, run `python ops/sync_k8s_configmaps.py` so the manifests stay byte-identical.

### Keeping `airj` and `airj.ps1` in step
Both CLIs implement the same commands. When you add a check or a command to one, mirror it in the other. On Windows PowerShell 5.1, avoid quoted Go-template arguments to native executables (e.g. `--format '{{.Label "x"}}'`), because PowerShell mangles them. The port pre-flight in `airj.ps1` parses `{{.Labels}}` for that reason. `airj.cmd` just forwards to `airj.ps1`.

### Compose project name
`docker-compose.yml` sets `name: ai-rj`. Do not pass `-p`, and do not start the stack from Docker Desktop or IDE tooling that picks a project name of its own. Otherwise a second copy of the stack starts under another name and holds the station ports.

---

## 6. Troubleshooting & FAQ

### 1. `failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine`
- **Cause**: Docker Desktop is installed, but the background daemon/engine has not finished starting.
- **Solution**:
  1. Open **Docker Desktop** from the Windows Start menu (or run `./airj start` which triggers it automatically).
  2. Look at the whale icon in the Windows notification tray until it states **"Docker Desktop is running"**.
  3. Re-run `./airj start` (or `.\airj.ps1 start`).

### 2. `.env: line XX: degrees: command not found`
- **Cause**: An environment variable containing spaces (e.g. `WEATHER_TEXT=29 degrees and partly cloudy`) was defined without enclosing quotes.
- **Solution**:
  Enclose string values with spaces in double quotes:
  ```ini
  WEATHER_TEXT="29 degrees and partly cloudy"
  ```
  *(The unified `./airj` CLI also contains a built-in safe parser that protects against unquoted values).*

### 3. Audio Ducking / FFmpeg Errors
- Ensure `ffmpeg` and `ffprobe` are on your system PATH.
- Run `ffmpeg -version` to verify.

### 4. API Key Issues with `LLM=adk` or `LLM=anthropic`
- For Google ADK: verify `GOOGLE_API_KEY` is set and valid.
- For Anthropic: verify `ANTHROPIC_API_KEY` is set and valid.
- If you don't have an API key, set `LLM=template` in `configs/local.env` to run completely offline!

### 5. Port Conflicts (:8000, :8080, :80 or :3000)
- Port 8000 (Icecast) and 8080 (API) are fixed in `docker-compose.yml`. Stop whatever else is listening there. Use `netstat -ano | findstr :8000` on Windows or `lsof -i :8000` on Linux/macOS to find it.
- Port 80 is the nginx web edge. Set `WEB_PORT=8081` (in `ai_rj_station/.env` or `configs/local.env`) to move it, then open `http://localhost:8081/`.
- Port 3000 is used by the web dev server (`./airj web`) and by Grafana in the compose `ops` profile. Set `AIRJ_WEB_PORT=3001` (environment or `web/.env.local`) to move the dev server.

### 6. `Station ports are held by containers outside the 'ai-rj' compose project`
```text
>> [ERROR] Station ports are held by containers outside the 'ai-rj' compose project:
     ai_rj_station ai_rj_station-icecast-1 :8000
>> Stop that stack, then re-run ./airj start:
>>   docker compose -p ai_rj_station down
```
- **Cause**: A second copy of the station is running under a different compose project name. Usually it is `ai_rj_station`, the folder name, from a `docker compose -p ...` run or from Docker Desktop / IDE tooling. Docker treats it as an unrelated stack, so its Icecast still holds `:8000` and `./airj stop` does not touch it.
- **Solution**: Run the printed command (e.g. `docker compose -p ai_rj_station down`), then `./airj start`. To see which project owns each container: `docker ps --format "{{.Label \"com.docker.compose.project\"}} {{.Names}} {{.Ports}}"`.
- If an earlier `./airj start` failed halfway, some `ai-rj-*` containers may be stuck in **Created**. `./airj start` recreates them once the port is free.

### 7. Liquidsoap container exits right after start
- Check `docker logs ai-rj-liquidsoap-1`. A script error prints the file, line and the offending expression.
- Reproduce without the stack: `./ops/check_configs.sh` (or `docker run --rm -v "$PWD/liquidsoap:/liq:ro" savonet/liquidsoap:v2.2.4 --check /liq/station.liq` from `ai_rj_station/`). See [Developer Notes](#changing-stationliq).

### 8. `./airj start` and `docker compose up` behave differently
- `./airj start` exports the values from `configs/local.env`. Plain `docker compose up` (from `ai_rj_station/`) reads `ai_rj_station/.env` instead.
- If that `.env` holds an expired API key or an old `RJ_LLM_MODEL`, every segment first makes three failed LLM calls and then falls back to the template writer. Keep both files in step, or set `LLM=template` when you have no working key.

### 9. Listeners drop every time the stack is restarted
- A repeated `./airj start` should report every service as up to date. `airj` and `airj.ps1` set `BUILDX_NO_DEFAULT_ATTESTATIONS=1` so image builds are repeatable; plain `docker compose up --build` without it rebuilds images with a new timestamp and recreates containers.
- `api` and `orchestrator` are still recreated when `ANTHROPIC_API_KEY` or `GOOGLE_API_KEY` in your shell differs from the last start (Compose passes them through). Start from the same shell settings.
- To restart one service only, run `docker compose up -d <service>` from `ai_rj_station/`.

### 10. Postgres warns about a collation version mismatch
- This happens on a `pgdata` volume created by an older image. Inside the `postgres` container, run `REINDEX DATABASE <db>;` then `ALTER DATABASE <db> REFRESH COLLATION VERSION;`.

### 11. `$'\r': command not found`, `/bin/sh^M: bad interpreter` or `exec /entrypoint.sh: no such file or directory` (Windows)
- **Cause**: shell scripts were checked out or saved with Windows (CRLF) line endings. Bash and the Linux containers cannot run them. The Icecast container is the usual victim because its `entrypoint.sh` is copied into the image.
- **Solution**: the repository's `.gitattributes` forces LF for these files. On a clone made before that file existed, refresh the working copy once, then rebuild:
  ```bash
  git rm -r --cached -q . && git reset --hard   # discards uncommitted changes: commit or stash first
  ./airj start
  ```
  In VS Code, check the status bar shows **LF** (not CRLF) for `*.sh`, `airj` and `station.liq` before saving them.

### 12. `./airj: Permission denied` or `./ops/check_configs.sh: Permission denied` (Linux / macOS)
- **Cause**: the file lost its executable bit, for example after copying the repository from a Windows machine or a ZIP download.
- **Solution**: `chmod +x airj scripts/*.sh ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station/{ops,scripts}/*.sh`, or run it through bash: `bash ./airj start`.

### 13. `permission denied while trying to connect to the Docker daemon socket` (Linux)
- **Cause**: your user is not in the `docker` group.
- **Solution**: `sudo usermod -aG docker "$USER"`, log out and back in, then check `docker info` works without `sudo`. Do not run `./airj` with `sudo`, because the venv and `scripts/.run/` would then be owned by root.

### 14. `python: command not found` (macOS / Linux) or `python` opens the Microsoft Store (Windows)
- macOS / Linux: use `python3` wherever this guide writes `python` (see §2.5). `./airj` already falls back to `python3`.
- Windows: install Python from python.org with **Add python.exe to PATH**, and turn off the Store aliases in **Settings → Apps → Advanced app settings → App execution aliases**.

### 15. `Filename too long` during `git clone` or `npm install` (Windows)
- Run `git config --global core.longpaths true`, clone into a short path such as `C:\src\arffy-ai-rj`, and retry. For npm, also enable Windows long paths: in an administrator PowerShell run `New-ItemProperty -Path HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem -Name LongPathsEnabled -Value 1 -PropertyType DWORD -Force`, then reboot.
