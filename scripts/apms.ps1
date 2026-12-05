param(
    [Parameter(Position = 0)]
    [ValidateSet("help", "build", "run", "test", "down", "clean")]
    [string]$Action = "run",

    [ValidateSet("kafka", "memory")]
    [string]$Backend = "kafka",

    [int]$Sessions = 500,
    [int]$BenchmarkSessions = 30,
    [string]$RunId = "RUN-V1-20261203"
)

$ErrorActionPreference = "Stop"

$env:EVENT_BUS_BACKEND = $Backend
$env:SIMULATION_RUN_ID = $RunId

$ProfileFlags = @()
$InfraServices = @("postgres")
if ($Backend -eq "kafka") {
    $ProfileFlags = @("--profile", "kafka")
    $InfraServices = @("postgres", "kafka")
}

function Invoke-Compose {
    param([string[]]$ComposeArgs)
    & docker compose @ComposeArgs
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose failed with exit code $LASTEXITCODE"
    }
}

switch ($Action) {
    "help" {
        Write-Output "APMS Windows Orchestration Script (.\scripts\apms.ps1):"
        Write-Output "  .\scripts\apms.ps1 build                     - Build production and test Docker images"
        Write-Output "  .\scripts\apms.ps1 run                       - Full Kafka + Postgres pipeline + UI on :8000"
        Write-Output "  .\scripts\apms.ps1 run -Backend memory       - Full Kafka-less Memory + Postgres pipeline"
        Write-Output "  .\scripts\apms.ps1 test                      - Execute full 123-test suite in tester container"
        Write-Output "  .\scripts\apms.ps1 down                      - Stop containers"
        Write-Output "  .\scripts\apms.ps1 clean                     - Stop containers and remove volumes"
    }
    "build" {
        Invoke-Compose ($ProfileFlags + @("--profile", "test", "build"))
    }
    "run" {
        if (-not (Test-Path "reports")) {
            New-Item -ItemType Directory -Path "reports" | Out-Null
        }
        $swTotal = [System.Diagnostics.Stopwatch]::StartNew()

        Invoke-Compose ($ProfileFlags + @("build", "app"))
        $tBuild = [int][Math]::Round($swTotal.Elapsed.TotalSeconds)
        Invoke-Compose ($ProfileFlags + @("up", "-d", "--wait") + $InfraServices)
        $tInfra = [int][Math]::Round($swTotal.Elapsed.TotalSeconds)

        Invoke-Compose ($ProfileFlags + @("run", "--rm", "--no-deps", "app", "sh", "-c", "alembic upgrade head && python -m apms.main pipeline --sessions $Sessions --reset --run-id $RunId --backend $Backend --benchmark-sessions $BenchmarkSessions --report-dir /app/reports"))
        $tPipe = [int][Math]::Round($swTotal.Elapsed.TotalSeconds)

        Invoke-Compose ($ProfileFlags + @("up", "-d", "--wait", "app"))
        $tUi = [int][Math]::Round($swTotal.Elapsed.TotalSeconds)

        $buildSec = $tBuild
        $infraSec = $tInfra - $tBuild
        $pipeSec = $tPipe - $tInfra
        $uiSec = $tUi - $tPipe
        $runtimeOnlySec = $tUi - $tBuild

        $pyScript = "import json, pathlib; p = pathlib.Path('/app/reports/last_run_runtime.json'); d = {'event_bus_backend': '$Backend', 'simulation_run_id': '$RunId', 'sessions': $Sessions, 'benchmark_sessions': $BenchmarkSessions, 'build_sec': $buildSec, 'containers_health_sec': $infraSec, 'pipeline_sim_eval_sec': $pipeSec, 'reports_ui_ready_sec': $uiSec, 'runtime_without_cold_build_sec': $runtimeOnlySec, 'total_duration_sec': $tUi, 'within_sla_180s': $tUi <= 180}; p.write_text(json.dumps(d, indent=2) + '\n', encoding='utf-8'); print(json.dumps(d, indent=2))"
        Invoke-Compose ($ProfileFlags + @("exec", "-T", "app", "python", "-c", $pyScript))
        Write-Output "APMS Dashboard ready at http://localhost:8000"
    }
    "test" {
        $env:EVENT_BUS_BACKEND = "kafka"
        Invoke-Compose @("--profile", "kafka", "--profile", "test", "build", "tester")
        Invoke-Compose @("--profile", "kafka", "up", "-d", "--wait", "postgres", "kafka")
        Invoke-Compose @("--profile", "kafka", "--profile", "test", "run", "--rm", "tester", "pytest", "-v")
    }
    "down" {
        Invoke-Compose @("--profile", "kafka", "--profile", "test", "down")
    }
    "clean" {
        Invoke-Compose @("--profile", "kafka", "--profile", "test", "down", "-v", "--remove-orphans")
    }
}
