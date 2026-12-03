# ==============================================================================
# Arffy AI-RJ PowerShell Product CLI
# Usage: .\airj.ps1 <command> [options]
# ==============================================================================
param(
    [Parameter(Position = 0)]
    [string]$Command = "help",

    [Parameter(Position = 1, ValueFromRemainingArguments = $true)]
    [string[]]$Rest
)

$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RunDir = Join-Path $RootDir "scripts\.run"
$LogDir = Join-Path $RunDir "logs"
$PidDir = Join-Path $RunDir "pids"

# Resolve station directory
$StationDir = Join-Path $RootDir "ai-rj-poc-implementation-assets\architecture\station-orchestrator-poc\ai_rj_station"
if (!(Test-Path (Join-Path $StationDir "docker-compose.yml"))) {
    if (Test-Path (Join-Path $RootDir "docker-compose.yml")) {
        $StationDir = $RootDir
    } else {
        $StationDir = $RootDir
    }
}

# Repeatable image builds (ENG-140): with Docker's containerd image store, the default provenance
# attestation carries a build timestamp, so every `compose up --build` produced a new image ID even
# when nothing changed, and Compose then recreated icecast/api/orchestrator/web (dropping listeners).
if (-not $env:BUILDX_NO_DEFAULT_ATTESTATIONS) { $env:BUILDX_NO_DEFAULT_ATTESTATIONS = "1" }

New-Item -ItemType Directory -Force -Path $LogDir, $PidDir | Out-Null

# Resolve Python Virtual Environment
$VenvPython = "python"
$VenvBin1 = Join-Path $RootDir "venv\Scripts\python.exe"
$VenvBin2 = Join-Path $StationDir "venv\Scripts\python.exe"
if (Test-Path $VenvBin1) {
    $VenvPython = $VenvBin1
} elseif (Test-Path $VenvBin2) {
    $VenvPython = $VenvBin2
}

function Format-Duration([int]$Seconds) {
    $ts = [System.TimeSpan]::FromSeconds($Seconds)
    return "{0:D2}:{1:D2}" -f [int]$ts.TotalMinutes, [int]$ts.Seconds
}

function Show-Help {
    Write-Host "==========================================" -ForegroundColor Cyan
    Write-Host "       Arffy AI-RJ PowerShell CLI         " -ForegroundColor Cyan
    Write-Host "==========================================" -ForegroundColor Cyan
    Write-Host "Usage: .\airj.ps1 <command> [options]"
    Write-Host ""
    Write-Host "Commands:"
    Write-Host "  clean        Remove __pycache__, test caches, build artifacts"
    Write-Host "  clean-sweep  Wipe venv and runtime cache directories"
    Write-Host "  clean-logs   Clear logs and stored process IDs"
    Write-Host "  build        Set up Python virtual environment and dependencies"
    Write-Host "  start        Start AI-RJ services with Docker Compose or standalone"
    Write-Host "  run          Run AI-RJ station orchestrator in foreground"
    Write-Host "  stop         Stop running AI-RJ background processes / containers"
    Write-Host "  restart      Restart all background services"
    Write-Host "  status       Check status, ports, and PID state"
    Write-Host "  test         Execute test suites with pytest"
    Write-Host "  deploy       Deploy with Docker Compose or Kubernetes"
    Write-Host "  web [MODE]   React web app: dev (default, :3000 hot reload), build, preview"
    Write-Host "  help         Show this help"
    Write-Host ""
    Write-Host "Examples:"
    Write-Host "  .\airj.ps1 clean"
    Write-Host "  .\airj.ps1 build"
    Write-Host "  .\airj.ps1 start"
    Write-Host "  .\airj.ps1 test"
    Write-Host "  .\airj.ps1 web"
    Write-Host "  .\airj.ps1 stop"
}

function Invoke-Web {
    # React (Vite) web app: player at /, admin console at /admin.html.
    #   web [dev]   dev server with hot reload on :3000, proxies /api + /ws to the API (:8080) and
    #               /live.mp3 to Icecast (:8000); override with AIRJ_API_URL / AIRJ_ICECAST_URL
    #   web build   production build into web/dist (what the nginx image serves)
    #   web preview serve the production build on :3000 with the same proxy
    param([string]$Mode = "dev")
    $webDir = Join-Path $StationDir "web"
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        throw "Node.js (>= 20) and npm are required for the React web app: https://nodejs.org/"
    }
    Push-Location $webDir
    try {
        if (-not (Test-Path (Join-Path $webDir "node_modules"))) {
            Write-Host ">> Installing web dependencies (first run)..." -ForegroundColor Cyan
            if (Test-Path (Join-Path $webDir "package-lock.json")) { npm ci --no-audit --no-fund } else { npm install --no-audit --no-fund }
            if ($LASTEXITCODE -ne 0) { throw "npm install failed" }
        }
        $webPort = if ($env:AIRJ_WEB_PORT) { $env:AIRJ_WEB_PORT } else { "3000" }
        if ($Mode -ne "build" -and (Get-NetTCPConnection -LocalPort $webPort -State Listen -ErrorAction SilentlyContinue)) {
            throw "Port $webPort is already in use (another dev server, or Grafana from the compose 'ops' profile). Stop it, or pick another port: `$env:AIRJ_WEB_PORT=3001; .\airj.ps1 web $Mode"
        }
        switch ($Mode) {
            "dev" {
                Write-Host ">> Launching Web Player (React dev server) on http://localhost:$webPort/  (admin: /admin.html)" -ForegroundColor Green
                npm run dev
            }
            "build" {
                Write-Host ">> Building React web app into $webDir\dist..." -ForegroundColor Green
                npm run build
            }
            "preview" {
                npm run build
                if ($LASTEXITCODE -ne 0) { throw "web build failed" }
                Write-Host ">> Serving production build on http://localhost:$webPort/  (admin: /admin.html)" -ForegroundColor Green
                npm run preview
            }
            default { throw "Unknown web mode '$Mode' (use dev, build or preview)" }
        }
        if ($LASTEXITCODE -ne 0) { throw "npm run $Mode failed" }
    } finally {
        Pop-Location
    }
}

$startTime = Get-Date
$status = "SUCCESS"
$exitCode = 0

try {
    switch ($Command.ToLowerInvariant()) {
        "clean" {
            Write-Host ">> Cleaning cache and build folders..." -ForegroundColor Yellow
            Get-ChildItem $RootDir -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
            Get-ChildItem $RootDir -Recurse -Directory -Filter ".pytest_cache" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
            if (Test-Path (Join-Path $StationDir "out")) {
                Remove-Item (Join-Path $StationDir "out") -Recurse -Force -ErrorAction SilentlyContinue
            }
            Write-Host "Clean completed." -ForegroundColor Green
        }
        "clean-sweep" {
            Write-Host ">> Deep nuclear clean..." -ForegroundColor Yellow
            Get-ChildItem $RootDir -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
            Get-ChildItem $RootDir -Recurse -Directory -Filter ".pytest_cache" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
            Remove-Item "$LogDir\*.log" -Force -ErrorAction SilentlyContinue
            Remove-Item "$PidDir\*.pid" -Force -ErrorAction SilentlyContinue
            if (Test-Path (Join-Path $RootDir "venv")) {
                Remove-Item (Join-Path $RootDir "venv") -Recurse -Force -ErrorAction SilentlyContinue
            }
            Write-Host "Clean-sweep finished. Run '.\airj.ps1 build' to reinitialize." -ForegroundColor Green
        }
        "clean-logs" {
            Remove-Item "$LogDir\*.log" -Force -ErrorAction SilentlyContinue
            Remove-Item "$PidDir\*.pid" -Force -ErrorAction SilentlyContinue
            Write-Host "Logs and PID files cleared." -ForegroundColor Green
        }
        "build" {
            Write-Host ">> Building AI-RJ environment..." -ForegroundColor Cyan
            $targetVenv = Join-Path $RootDir "venv"
            if (!(Test-Path $targetVenv)) {
                Write-Host "Creating virtual environment in $targetVenv..."
                python -m venv $targetVenv
            }
            $VenvPython = Join-Path $targetVenv "Scripts\python.exe"
            & $VenvPython -m pip install --upgrade pip

            $reqFile = Join-Path $StationDir "orchestrator\requirements.txt"
            if (!(Test-Path $reqFile)) {
                $reqFile = Join-Path $RootDir "requirements.txt"
            }
            if (Test-Path $reqFile) {
                Write-Host "Installing requirements from $reqFile..."
                & $VenvPython -m pip install -r $reqFile
            }
            Write-Host "Build finished successfully." -ForegroundColor Green
        }
        "start" {
            Write-Host ">> Starting AI-RJ station..." -ForegroundColor Cyan
            $dockerComposeFile = Join-Path $StationDir "docker-compose.yml"
            $dockerCmd = Get-Command docker -ErrorAction SilentlyContinue
            if ($dockerCmd -and (Test-Path $dockerComposeFile)) {
                $daemonRunning = $false
                try {
                    $null = docker info 2>&1
                    if ($LASTEXITCODE -eq 0) { $daemonRunning = $true }
                } catch {
                    $daemonRunning = $false
                }

                if ($daemonRunning) {
                    Write-Host "Docker daemon active. Launching station stack with Docker Compose..." -ForegroundColor Green
                    # A stack from another compose project (e.g. an old "ai_rj_station" run) holding the
                    # station's published ports makes `up` fail half-way: say so up front.
                    $webPortPub = if ($env:WEB_PORT) { $env:WEB_PORT } else { "80" }
                    $conflicts = foreach ($port in @("8000", "8080", $webPortPub)) {
                        # {{.Labels}} (no quoted template args: Windows PowerShell mangles those for native exes)
                        docker ps --filter "publish=$port" --format "{{.Names}}|{{.Labels}}" | Where-Object { $_ } | ForEach-Object {
                            $name, $labels = $_ -split '\|', 2
                            $proj = if ($labels -match 'com\.docker\.compose\.project=([^,]+)') { $Matches[1] } else { "" }
                            if ($proj -ne "ai-rj") { "$proj $name :$port" }
                        }
                    }
                    $conflicts = @($conflicts | Sort-Object -Unique)
                    if ($conflicts.Count -gt 0) {
                        Write-Host ""
                        Write-Host ">> [ERROR] Station ports are held by containers outside the 'ai-rj' compose project:" -ForegroundColor Red
                        $conflicts | ForEach-Object { Write-Host "     $_" }
                        $conflicts | ForEach-Object { ($_ -split ' ')[0] } | Where-Object { $_ } | Sort-Object -Unique | ForEach-Object {
                            Write-Host ">> Stop that stack, then re-run .\airj.ps1 start:" -ForegroundColor Yellow
                            Write-Host ">>   docker compose -p $_ down" -ForegroundColor Yellow
                        }
                        throw "Port conflict with another compose project"
                    }
                    Push-Location $StationDir
                    try {
                        docker compose up -d --build
                    } finally {
                        Pop-Location
                    }
                    Write-Host "Station running in background." -ForegroundColor Green
                    Write-Host ">> Direct stream: http://localhost:8000/live.mp3" -ForegroundColor Cyan
                    Write-Host ">> Launch Web Player: .\airj.ps1 web" -ForegroundColor Cyan
                } else {
                    Write-Warning "Docker is installed, but Docker Desktop engine is not running!"
                    Write-Host ">> Docker daemon check failed (unable to connect to Docker API engine)." -ForegroundColor Yellow
                    $dockerExe = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
                    if (Test-Path $dockerExe) {
                        Write-Host ">> Launching Docker Desktop in the background..." -ForegroundColor Yellow
                        Start-Process $dockerExe
                        Write-Host ">> Docker Desktop is starting. Please wait ~25 seconds for the engine to initialize, then re-run:" -ForegroundColor Yellow
                        Write-Host "   .\airj.ps1 start" -ForegroundColor Cyan
                        Write-Host ""
                        Write-Host ">> Alternatively, to run the station offline without Docker in the meantime:" -ForegroundColor Yellow
                        Write-Host "   .\airj.ps1 run orchestrator" -ForegroundColor Cyan
                    } else {
                        Write-Host ">> Please start Docker Desktop from your Start Menu, wait until it says 'Engine running', then re-run:" -ForegroundColor Yellow
                        Write-Host "   .\airj.ps1 start" -ForegroundColor Cyan
                    }
                    $exitCode = 1
                    $status = "FAILED"
                }
            } else {
                $pidFile = Join-Path $PidDir "orchestrator.pid"
                $logFile = Join-Path $LogDir "orchestrator.log"
                $errFile = Join-Path $LogDir "orchestrator.err.log"

                Write-Host "Launching Python orchestrator in background..."
                $stationPy = Join-Path $StationDir "orchestrator\station.py"
                $proc = Start-Process -FilePath $VenvPython -ArgumentList $stationPy `
                    -WorkingDirectory $StationDir -RedirectStandardOutput $logFile -RedirectStandardError $errFile `
                    -WindowStyle Hidden -PassThru
                Set-Content -Path $pidFile -Value $proc.Id
                Write-Host "Started orchestrator with PID $($proc.Id) (Log: $logFile)" -ForegroundColor Green
            }
        }
        "run" {
            $target = if ($Rest.Count -gt 0) { $Rest[0] } else { "orchestrator" }
            if ($target -eq "web") {
                $mode = if ($Rest.Count -gt 1) { $Rest[1] } else { "dev" }
                Invoke-Web $mode
            } else {
                Push-Location $StationDir
                try {
                    & $VenvPython -m orchestrator.station @Rest
                } finally {
                    Pop-Location
                }
            }
        }
        "stop" {
            Write-Host ">> Stopping AI-RJ services..." -ForegroundColor Yellow
            $dockerComposeFile = Join-Path $StationDir "docker-compose.yml"
            $dockerCmd = Get-Command docker -ErrorAction SilentlyContinue
            if ($dockerCmd -and (Test-Path $dockerComposeFile)) {
                Push-Location $StationDir
                try {
                    docker compose down
                } finally {
                    Pop-Location
                }
            }

            Get-ChildItem $PidDir -Filter "*.pid" -ErrorAction SilentlyContinue | ForEach-Object {
                $pId = (Get-Content $_.FullName).Trim()
                if ($pId -and (Get-Process -Id $pId -ErrorAction SilentlyContinue)) {
                    Write-Host "Stopping PID $pId..."
                    Stop-Process -Id $pId -Force
                }
                Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue
            }
            Write-Host "All services stopped." -ForegroundColor Green
        }
        "status" {
            Write-Host "==========================================================" -ForegroundColor Cyan
            Write-Host " AI-RJ SERVICE STATUS" -ForegroundColor Cyan
            Write-Host "==========================================================" -ForegroundColor Cyan
            $dockerComposeFile = Join-Path $StationDir "docker-compose.yml"
            $dockerCmd = Get-Command docker -ErrorAction SilentlyContinue
            if ($dockerCmd -and (Test-Path $dockerComposeFile)) {
                Push-Location $StationDir
                try {
                    docker compose ps
                } finally {
                    Pop-Location
                }
            }

            $pidFile = Join-Path $PidDir "orchestrator.pid"
            $isRunning = $false
            if (Test-Path $pidFile) {
                $pId = (Get-Content $pidFile).Trim()
                if ($pId -and (Get-Process -Id $pId -ErrorAction SilentlyContinue)) {
                    $isRunning = $true
                    Write-Host ("{0,-20} {1,-10} {2,-12} {3,-10}" -f "orchestrator", "8000", "RUNNING", $pId) -ForegroundColor Green
                }
            }
            if (!$isRunning) {
                Write-Host ("{0,-20} {1,-10} {2,-12} {3,-10}" -f "orchestrator", "8000", "STOPPED", "-")
            }

            $statusJson = Join-Path $StationDir "data\status.json"
            if (Test-Path $statusJson) {
                Write-Host ""
                Write-Host "--- Station Playout Status (data\status.json) ---" -ForegroundColor Yellow
                Get-Content $statusJson
            }
            Write-Host "==========================================================" -ForegroundColor Cyan
        }
        "test" {
            Write-Host ">> Executing AI-RJ test suites..." -ForegroundColor Cyan
            Push-Location $StationDir
            try {
                & $VenvPython -m pytest tests/ -v @Rest
            } finally {
                Pop-Location
            }
        }
        "web" {
            $mode = if ($Rest.Count -gt 0) { $Rest[0] } else { "dev" }
            Invoke-Web $mode
        }
        "deploy" {
            $target = if ($Rest.Count -gt 0) { $Rest[0] } else { "compose" }
            if ($target -in @("k8s", "kubernetes")) {
                Write-Host "Applying Kubernetes manifests..." -ForegroundColor Cyan
                $k8sDir = Join-Path $StationDir "k8s"
                kubectl apply -k $k8sDir
            } else {
                Write-Host "Deploying with Docker Compose..." -ForegroundColor Cyan
                Push-Location $StationDir
                try {
                    docker compose up -d --build
                } finally {
                    Pop-Location
                }
            }
        }
        "help" {
            Show-Help
        }
        default {
            Write-Warning "Unknown command: $Command"
            Show-Help
            $exitCode = 1
            $status = "FAILED"
        }
    }
} catch {
    $exitCode = 1
    $status = "FAILED"
    Write-Host "ERROR: $_" -ForegroundColor Red   # not Write-Error: with ErrorActionPreference=Stop it would rethrow before the report
} finally {
    $endTime = Get-Date
    $duration = Format-Duration ([int]($endTime - $startTime).TotalSeconds)
    Write-Host ""
    Write-Host "==========================================" -ForegroundColor Cyan
    Write-Host "       AI-RJ COMMAND STATUS REPORT        " -ForegroundColor Cyan
    Write-Host "==========================================" -ForegroundColor Cyan
    Write-Host " Command:   airj $Command $($Rest -join ' ')"
    Write-Host " Status:    $status"
    Write-Host " Exit code: $exitCode"
    Write-Host " Started:   $startTime"
    Write-Host " Finished:  $endTime"
    Write-Host " Duration:  $duration"
    Write-Host "==========================================" -ForegroundColor Cyan
    if ($exitCode -ne 0) {
        exit $exitCode
    }
}
