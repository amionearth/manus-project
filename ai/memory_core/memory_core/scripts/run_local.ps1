[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Python = Join-Path $Root '.venv\Scripts\python.exe'
$RuntimeDirectory = Join-Path $Root 'vendor\llama.cpp\windows-cpu-x64'
$ChatModel = Join-Path $Root 'models\lfm25\LFM2.5-1.2B-Instruct-Q4_K_M.gguf'
$EmbeddingModel = Join-Path $Root 'models\embedding\LFM2.5-Embedding-350M-Q4_K_M.gguf'
$Logs = Join-Path $Root 'logs'

if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw 'Python environment is missing. Run .\scripts\install_local_ai.ps1 first.'
}
foreach ($model in @($ChatModel, $EmbeddingModel)) {
    if (-not (Test-Path -LiteralPath $model -PathType Leaf)) {
        throw "Model is missing: $model. Run .\scripts\install_local_ai.ps1 first."
    }
}

if ($env:LLAMA_CPP_SERVER) {
    $serverCommand = Get-Command $env:LLAMA_CPP_SERVER -ErrorAction Stop
    $ServerPath = $serverCommand.Source
} else {
    $server = Get-ChildItem -LiteralPath $RuntimeDirectory -Filter 'llama-server.exe' -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $server) { throw 'llama-server.exe is missing. Run .\scripts\install_local_ai.ps1 first.' }
    $ServerPath = $server.FullName
}

function Test-PortListening([int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $pending = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
        if (-not $pending.AsyncWaitHandle.WaitOne(500)) { return $false }
        $client.EndConnect($pending)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

foreach ($port in @(8080, 8081, 8765)) {
    if (Test-PortListening $port) { throw "Port $port is already in use. Stop that service before starting memory_core." }
}

function ConvertTo-ArgumentLine([string[]]$Arguments) {
    $quoted = foreach ($argument in $Arguments) {
        if ($argument -match '[\s"]') { '"' + $argument.Replace('"', '\"') + '"' }
        else { $argument }
    }
    return ($quoted -join ' ')
}

function Wait-Health([string]$Name, [int]$Port, [System.Diagnostics.Process]$Process) {
    for ($i = 0; $i -lt 180; $i++) {
        try {
            $response = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2
            if ($response) {
                Write-Host "$Name is ready on 127.0.0.1:$Port"
                return
            }
        } catch { }
        $Process.Refresh()
        if ($Process.HasExited) { throw "$Name exited during startup. Check logs/ for details." }
        Start-Sleep -Seconds 1
    }
    throw "Timed out waiting for $Name. Check logs/ for details."
}

function Stop-ChildProcess([System.Diagnostics.Process]$Process) {
    if ($null -eq $Process) { return }
    try {
        $Process.Refresh()
        if (-not $Process.HasExited) {
            $Process.Kill()
            $Process.WaitForExit(5000) | Out-Null
        }
    } catch { }
}

New-Item -ItemType Directory -Path $Logs, (Join-Path $Root 'data') -Force | Out-Null
$chatProcess = $null
$embeddingProcess = $null
$apiProcess = $null

try {
    $chatThreads = if ($env:CHAT_THREADS) { [int]$env:CHAT_THREADS } else { 4 }
    $embeddingThreads = if ($env:EMBED_THREADS) { [int]$env:EMBED_THREADS } else { 2 }
    $chatArgs = @('-m', $ChatModel, '-ngl', '0', '--host', '127.0.0.1', '--port', '8080', '--ctx-size', '2048', '--threads', "$chatThreads", '--threads-batch', "$chatThreads", '--parallel', '1', '--alias', 'LiquidAI/LFM2.5-1.2B-Instruct', '--no-webui')
    $embeddingArgs = @('-m', $EmbeddingModel, '-ngl', '0', '--host', '127.0.0.1', '--port', '8081', '--ctx-size', '512', '--threads', "$embeddingThreads", '--threads-batch', "$embeddingThreads", '--parallel', '1', '--embeddings', '--alias', 'LiquidAI/LFM2.5-Embedding-350M', '--no-webui')

    $chatProcess = Start-Process -FilePath $ServerPath -ArgumentList (ConvertTo-ArgumentLine $chatArgs) -WorkingDirectory $Root -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'llama-chat.log') -RedirectStandardError (Join-Path $Logs 'llama-chat.err.log')
    $embeddingProcess = Start-Process -FilePath $ServerPath -ArgumentList (ConvertTo-ArgumentLine $embeddingArgs) -WorkingDirectory $Root -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'llama-embedding.log') -RedirectStandardError (Join-Path $Logs 'llama-embedding.err.log')

    Wait-Health 'Chat model' 8080 $chatProcess
    Wait-Health 'Embedding model' 8081 $embeddingProcess

    & $Python (Join-Path $Root 'scripts\seed_demo.py') --config (Join-Path $Root 'config.yaml')
    if ($LASTEXITCODE -ne 0) { throw "Demo database seeding failed with exit code $LASTEXITCODE." }

    $apiArgs = @('-m', 'memory_core', 'serve', '--config', (Join-Path $Root 'config.yaml'))
    $apiProcess = Start-Process -FilePath $Python -ArgumentList (ConvertTo-ArgumentLine $apiArgs) -WorkingDirectory $Root -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $Logs 'memory-core-api.log') -RedirectStandardError (Join-Path $Logs 'memory-core-api.err.log')
    Wait-Health 'memory_core API' 8765 $apiProcess

    Write-Host 'Local API: http://127.0.0.1:8765'
    Write-Host 'Try: .\.venv\Scripts\python.exe .\scripts\query_local.py "Where are my house keys now?"'
    Write-Host 'Press Ctrl+C to stop the API and both model servers.'
    Wait-Process -Id $apiProcess.Id
    $apiProcess.Refresh()
    if ($apiProcess.ExitCode -ne 0) { throw "memory_core API exited with code $($apiProcess.ExitCode)." }
} finally {
    Stop-ChildProcess $apiProcess
    Stop-ChildProcess $embeddingProcess
    Stop-ChildProcess $chatProcess
}
