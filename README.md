# Arffy AI-RJ — Autonomous 24×7 AI Radio Station

Arffy **AI-RJ** is an enterprise-grade autonomous continuous radio broadcasting station powered by an AI Radio Jockey. It autonomously selects music tracks, writes and speaks dynamic contextual links between songs, ducks the music under speech over the instrumental intro, maintains a look-ahead buffer, and streams live via Liquidsoap and Icecast.

- **GitLab Repository URL**: `https://gitlab.arffys.com/arffy-products/arffy-ai-rj`

```text
Song intro/input
       ↓
    LLM / ADK Multi-Agent (dj_agent, break_agent, moderation_agent)
       ↓
     TTS (Edge-TTS / Pi
     per ONNX)
       ↓
  Audio Mixing (sidechain ducking & -16 LUFS normalization)
       ↓
  Song/Audio Queue
       ↓
   Scheduler (Clock pattern & rotation rules)
       ↓
10-minute Look-Ahead Buffer (TARGET_BUFFER_S = 600s)
       ↓
   Liquidsoap (telnet queue + safe fallback playlist)
       ↓
    Icecast 2 (live.mp3 stream mount on :8000)
       ↓
 Live Radio Broadcast (http://localhost:8000/live.mp3)
```

---

## Unified Product CLI (`./airj`, `airj.ps1`, `airj.cmd`)

| Platform | Invocation |
|---|---|
| **Linux / macOS / Git Bash** | `./airj <command>` |
| **Windows PowerShell** | `.\airj.ps1 <command>` |
| **Windows Command Prompt** | `airj <command>` |

### Common CLI Lifecycle Commands

> Before running, make sure Docker is running: Docker Desktop on Windows/macOS (`./airj start` tries to launch it), or `sudo systemctl start docker` on Linux. Supported OS versions (Windows 10/11, macOS 13+, Ubuntu/Debian/Fedora) and per-OS install steps: [docs/developer-guide/SETUP.md §2](docs/developer-guide/SETUP.md#2-prerequisites--toolchain-setup).


```bash
./airj clean         # Wipe pycache, pytest caches, and temporary audio artifacts
./airj clean-sweep   # Deep clean: wipes venv and runtime cache directories
./airj clean-logs    # Clear runtime logs and PID files (scripts/.run/)
./airj build         # Set up Python virtual environment and install dependencies
./airj start         # Start station in background with Docker Compose
./airj run           # Run orchestrator in foreground for live dev / debugging
./airj stop          # Gracefully stop running containers and background processes
./airj restart       # Restart background services
./airj status        # Check status, open ports (:8000, :1234), and buffer health
./airj test          # Execute automated pytest test suites (400 passed, 9 skipped)
./airj web           # React web app dev server on :3000 (also: ./airj web build | preview)
./airj deploy        # Deploy via Docker Compose or Kubernetes manifests
```

Every command is wrapped by the standard `AIRJ_STATUS_WRAP` duration and exit code report banner.

---

## Repository & Documentation Layout

All project documentation is organized under dedicated subdirectories in `docs/`:

```text
arffy-ai-rj/
├── airj                                   # Unified POSIX Bash CLI script
├── airj.ps1                               # Unified PowerShell CLI script
├── airj.cmd                               # Windows CMD trampoline
├── configs/
│   ├── local.env.example                  # Environment configuration template
│   └── local.env                          # Local developer overrides (gitignored)
├── scripts/
│   ├── _airj_lib.sh                       # Shared CLI helper library
│   ├── service-names.txt                  # Component & port registry
│   └── .run/                              # Runtime process PIDs and logs (gitignored)
│
├── docs/                                  # Structured Documentation Hub
│   ├── developer-guide/
│   │   └── SETUP.md                       # Comprehensive Developer Setup & Run Guide
│   ├── technologies/
│   │   ├── TECHNOLOGIES.md                # MCP, RAG, Google ADK & Models Deep Dive (Markdown)
│   │   ├── TECHNOLOGIES.pdf               # Printable PDF version with architecture diagrams
│   │   └── images/                        # Generated architecture & DSP diagram assets
│   ├── presentation/
│   │   └── ai_rj_technologies_presentation.pptx # Technical presentation deck for engineers
│   ├── user-guide/
│   │   ├── USER_GUIDE.md                  # End-user & listener guide with screenshots
│   │   └── screenshots/                   # Web player, Icecast, Dedications & CLI screenshots
│   ├── architecture/
│   │   ├── AI_MULTI_AGENT_BOILERPLATE.md  # Multi-Agent Boilerplate Architecture Specification
│   │   ├── SINGLE_SONG_DUCKING_POC.md     # Reference audio ducking PoC notes
│   │   └── STATION_ORCHESTRATOR_POC.md    # Reference station orchestrator notes
│   ├── skills/
│   │   ├── AI_Agentic_Product_Skills_Hiring_Matrix.md # Enterprise AI agentic skills matrix
│   │   └── AI_RJ_Skills_Hiring_Matrix.md              # Domain-specific audio/radio skills matrix
│   └── plan/
│       ├── AI_Radio_Jockey_Implementation_Plan.md
│       └── AI_Radio_Jockey_Implementation_Plan.pdf
│
├── ai-rj-poc-implementation-assets/
│   └── architecture/
│       └── station-orchestrator-poc/
│           └── ai_rj_station/             # Station core implementation
│               ├── docker-compose.yml     # Icecast + Liquidsoap + Orchestrator 

│               ├── orchestrator/          # Python scheduler, ADK multi-agent, MCP servers
│               │   └── adk/core/          # Generic reusable boilerplate core (agents, MCP, RAG, guardrails)
│               ├── liquidsoap/            # Playout engine config (station.liq)
│               ├── icecast/               # Icecast streaming server Dockerfile & template
│               ├── data/                  # Music library, safe audio, and runtime state
│               ├── tests/                 # Automated pytest suites (47/47 tests passing)
│               ├── k8s/                   # Kubernetes production manifests
│               └── web/                   # React + Vite web app: player (/) + admin console (/admin.html)
│
├── .gitlab-ci.yml                         # GitLab CI pipeline configuration
└── README.md                              # This file
```

---

## Quickstart — Running in 3 Steps

### 1. Configure Local Environment
```bash
# Windows PowerShell:
Copy-Item configs\local.env.example configs\local.env

# Linux / macOS:
cp configs/local.env.example configs/local.env
```
*(Runs fully offline in deterministic template mode by default; add `GOOGLE_API_KEY` for Google ADK agents or `ANTHROPIC_API_KEY` for Claude).*

### 2. Build Toolchain & Dependencies
- **Windows**: `.\airj.ps1 build`
- **Linux / macOS**: `./airj build`

### 3. Start the Station
- **Windows**: `.\airj.ps1 start`
- **Linux / macOS**: `./airj start`

### 4. Listen & Interact
* **Direct Audio Stream**: [http://localhost:8000/live.mp3](http://localhost:8000/live.mp3)
* **Web Player UI**: with the stack running, open [http://localhost/](http://localhost/) (nginx serves the React build). For UI development run `./airj web` and open [http://localhost:3000/](http://localhost:3000/) (hot reload; admin console at `/admin.html`)
* **Check Health**: Run `./airj status`
