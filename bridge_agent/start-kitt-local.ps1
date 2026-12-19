[CmdletBinding()]
param(
    [int]$ApiPort = 8000,
    [int]$SignerPort = 8765,
    [string]$ProfileId = "default",
    [string]$TerminalPath = "",
    [switch]$SkipTerminalCheck
)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$python = Join-Path $root ".venv\Scripts\python.exe"
$signer = Join-Path $root "bridge_agent\python\kitt_local_signer.py"
$logDir = Join-Path $root "logs\local-bridge"
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "KITT virtual-environment Python is missing: $python" }
if (-not (Test-Path -LiteralPath $signer -PathType Leaf)) { throw "KITT local signer is missing: $signer" }
if ($ProfileId -notmatch '^[A-Za-z0-9_-]{1,64}
function Get-ListeningProcess([int]$Port) {
    $connection = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($connection) { return Get-CimInstance Win32_Process -Filter "ProcessId = $($connection.OwningProcess)" }
    return $null
}
function Wait-HttpReady([string]$Url, [int]$Seconds, [string]$Component) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    do {
        try {
            $response = Invoke-RestMethod -Uri $Url -TimeoutSec 3
            if ($response.system -eq "KITT" -or $response.status -in @("online", "ok", "healthy")) { return $response }
        } catch { Start-Sleep -Seconds 2 }
    } while ((Get-Date) -lt $deadline)
    throw "$Component did not become ready at $Url. Inspect logs in $logDir."
}
if (-not $SkipTerminalCheck) {
    $terminal = Get-Process -Name terminal64 -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $terminal -and $TerminalPath) {
        Start-Process -FilePath $TerminalPath | Out-Null
        Start-Sleep -Seconds 5
        $terminal = Get-Process -Name terminal64 -ErrorAction SilentlyContinue | Select-Object -First 1
    }
    if (-not $terminal -and -not $TerminalPath) {
        $programFilesX86 = [Environment]::GetFolderPath("ProgramFilesX86")
        $terminalCandidates = @((Join-Path $env:ProgramFiles "MetaTrader 5\terminal64.exe"),(Join-Path $programFilesX86 "MetaTrader 5\terminal64.exe")) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) }
        if (-not $terminalCandidates) {
            $terminalRoot = Join-Path $env:APPDATA "MetaQuotes\Terminal"
            if (Test-Path $terminalRoot) { $terminalCandidates = @(Get-ChildItem $terminalRoot -Filter terminal64.exe -File -Recurse -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName) }
        }
        if ($terminalCandidates.Count -gt 0) { Start-Process -FilePath $terminalCandidates[0] | Out-Null; Start-Sleep -Seconds 5 }
        else { throw "MetaTrader 5 terminal64.exe was not found. Install or open MT5, then rerun this launcher." }
    }
    $mt5Check = @'
import MetaTrader5 as mt5
import sys
terminal_path = sys.argv[1] if len(sys.argv) > 1 else ""
initialised = mt5.initialize(path=terminal_path) if terminal_path else mt5.initialize()
if not initialised:
    raise SystemExit("MT5 initialize failed: " + str(mt5.last_error()))
try:
    account = mt5.account_info()
    if account is None:
        raise SystemExit("MT5 account information is unavailable: " + str(mt5.last_error()))
    print("MT5_CONNECTED")
    print("BROKER_COMPANY=" + str(account.company))
    print("BROKER_SERVER=" + str(account.server))
    print("ACCOUNT_MODE=" + ("DEMO" if account.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO else "REAL" if account.trade_mode == mt5.ACCOUNT_TRADE_MODE_REAL else "CONTEST"))
finally:
    mt5.shutdown()
'@
    # Passing multiline Python through -c is fragile in Windows PowerShell because
    # native argument quoting can truncate the script. Write a temporary UTF-8 file
    # and invoke it by path instead; never include account credentials in output.
    $mt5CheckPath = Join-Path ([System.IO.Path]::GetTempPath()) ("kitt-mt5-check-" + [guid]::NewGuid().ToString("N") + ".py")
    try {
        Set-Content -LiteralPath $mt5CheckPath -Value $mt5Check -Encoding UTF8
        $mt5Output = & $python $mt5CheckPath $TerminalPath 2>&1
        $mt5ExitCode = $LASTEXITCODE
    } finally {
        Remove-Item -LiteralPath $mt5CheckPath -Force -ErrorAction SilentlyContinue
    }
    if ($mt5ExitCode -ne 0 -or ($mt5Output -join " ") -notmatch "MT5_CONNECTED") { throw "KITT Python cannot read the active MT5 terminal. Confirm MT5 is logged in and install bridge_agent\python\requirements.txt. Details: $($mt5Output -join ' ')" }
    Write-Host ($mt5Output -join " ")
}
# Use the intentionally public liveness endpoint; runtime diagnostics require an authenticated dashboard session.
$apiUrl = "http://127.0.0.1:$ApiPort/status"
$apiListener = Get-ListeningProcess -Port $ApiPort
if ($apiListener) {
    try {
        $health = Invoke-RestMethod -Uri $apiUrl -TimeoutSec 5
        if ($health.system -ne "KITT") { throw "A different service owns port $ApiPort." }
        Write-Host "KITT API already running; reusing it (PID $($apiListener.ProcessId))."
    } catch { throw "Port $ApiPort is occupied by a process that did not identify itself as KITT. No process was stopped. $($_.Exception.Message)" }
} else {
    $apiOut = Join-Path $logDir "api.stdout.log"; $apiErr = Join-Path $logDir "api.stderr.log"
    $apiCommand = "& '$python' -m uvicorn app.main:app --host 127.0.0.1 --port $ApiPort"
    Start-Process -FilePath "powershell.exe" -ArgumentList @("-NoProfile","-ExecutionPolicy","Bypass","-Command",$apiCommand) -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $apiOut -RedirectStandardError $apiErr | Out-Null
    $null = Wait-HttpReady -Url $apiUrl -Seconds 45 -Component "KITT API"
    Write-Host "KITT API started on loopback port $ApiPort."
}
$signerListener = Get-ListeningProcess -Port $SignerPort
$expectedSignerArgs = "--profile $ProfileId --port $SignerPort"
if ($TerminalPath) { $expectedSignerArgs += " --terminal-path $TerminalPath" }
if ($signerListener) {
    $commandLine = [string]$signerListener.CommandLine
    if ($commandLine -notmatch [regex]::Escape("kitt_local_signer.py") -or
        $commandLine -notmatch [regex]::Escape("--profile $ProfileId") -or
        $commandLine -notmatch [regex]::Escape("--port $SignerPort") -or
        ($TerminalPath -and $commandLine -notmatch [regex]::Escape($TerminalPath))) {
        throw "Port $SignerPort is occupied by a signer with a different profile/terminal configuration. No process was stopped."
    }
    Write-Host "KITT signer already running for profile $ProfileId; reusing it (PID $($signerListener.ProcessId))."
} else {
    $signerOut = Join-Path $logDir "signer-$ProfileId-$SignerPort.stdout.log"
    $signerErr = Join-Path $logDir "signer-$ProfileId-$SignerPort.stderr.log"
    $signerCommand = "& '$python' '$signer' --profile '$ProfileId' --port $SignerPort"
    if ($TerminalPath) {
        $escapedTerminalPath = $TerminalPath.Replace("'", "''")
        $signerCommand += " --terminal-path '$escapedTerminalPath'"
    }
    $encodedCommand = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($signerCommand))
    Start-Process -FilePath "powershell.exe" -ArgumentList @("-NoProfile","-ExecutionPolicy","Bypass","-EncodedCommand",$encodedCommand) -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $signerOut -RedirectStandardError $signerErr | Out-Null
    $deadline = (Get-Date).AddSeconds(30)
    do { Start-Sleep -Milliseconds 500; $signerListener = Get-ListeningProcess -Port $SignerPort } while (-not $signerListener -and (Get-Date) -lt $deadline)
    if (-not $signerListener -or [string]$signerListener.CommandLine -notmatch [regex]::Escape("kitt_local_signer.py") -or
        [string]$signerListener.CommandLine -notmatch [regex]::Escape("--profile $ProfileId")) {
        throw "KITT signer did not bind for profile $ProfileId on port $SignerPort. Inspect $signerErr; never share .env secrets."
    }
    Write-Host "KITT local signer started for profile $ProfileId on loopback port $SignerPort."
}
Write-Host ""
Write-Host "KITT local services are ready."
Write-Host "API:    $apiUrl"
Write-Host "Profile: $ProfileId"
Write-Host "Signer:  http://127.0.0.1:$SignerPort (loopback only)"
if ($TerminalPath) { Write-Host "MT5:     $TerminalPath" }
Write-Host "Logs:   $logDir"
Write-Host "Broker order execution remains disabled by the EA default switches."
Write-Host "Attach the KITT EA to one EURUSD or XAUUSD chart once, then save that MT5 chart profile/template for restoration after restart."
) { throw "ProfileId must contain only letters, numbers, underscores or hyphens (1-64 characters)." }
if ($SignerPort -lt 1024 -or $SignerPort -gt 65535) { throw "SignerPort must be between 1024 and 65535." }
if ($TerminalPath -and -not (Test-Path -LiteralPath $TerminalPath -PathType Leaf)) { throw "TerminalPath must point to an existing terminal64.exe: $TerminalPath" }
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
function Get-ListeningProcess([int]$Port) {
    $connection = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($connection) { return Get-CimInstance Win32_Process -Filter "ProcessId = $($connection.OwningProcess)" }
    return $null
}
function Wait-HttpReady([string]$Url, [int]$Seconds, [string]$Component) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    do {
        try {
            $response = Invoke-RestMethod -Uri $Url -TimeoutSec 3
            if ($response.system -eq "KITT" -or $response.status -in @("online", "ok", "healthy")) { return $response }
        } catch { Start-Sleep -Seconds 2 }
    } while ((Get-Date) -lt $deadline)
    throw "$Component did not become ready at $Url. Inspect logs in $logDir."
}
if (-not $SkipTerminalCheck) {
    $terminal = Get-Process -Name terminal64 -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $terminal) {
        $programFilesX86 = [Environment]::GetFolderPath("ProgramFilesX86")
        $terminalCandidates = @((Join-Path $env:ProgramFiles "MetaTrader 5\terminal64.exe"),(Join-Path $programFilesX86 "MetaTrader 5\terminal64.exe")) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) }
        if (-not $terminalCandidates) {
            $terminalRoot = Join-Path $env:APPDATA "MetaQuotes\Terminal"
            if (Test-Path $terminalRoot) { $terminalCandidates = @(Get-ChildItem $terminalRoot -Filter terminal64.exe -File -Recurse -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName) }
        }
        if ($terminalCandidates.Count -gt 0) { Start-Process -FilePath $terminalCandidates[0] | Out-Null; Start-Sleep -Seconds 5 }
        else { throw "MetaTrader 5 terminal64.exe was not found. Install or open MT5, then rerun this launcher." }
    }
    $mt5Check = @'
import MetaTrader5 as mt5
if not mt5.initialize():
    raise SystemExit("MT5 initialize failed: " + str(mt5.last_error()))
try:
    account = mt5.account_info()
    if account is None:
        raise SystemExit("MT5 account information is unavailable: " + str(mt5.last_error()))
    print("MT5_CONNECTED")
    print("BROKER_COMPANY=" + str(account.company))
    print("BROKER_SERVER=" + str(account.server))
    print("ACCOUNT_MODE=" + ("DEMO" if account.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO else "REAL" if account.trade_mode == mt5.ACCOUNT_TRADE_MODE_REAL else "CONTEST"))
finally:
    mt5.shutdown()
'@
    # Passing multiline Python through -c is fragile in Windows PowerShell because
    # native argument quoting can truncate the script. Write a temporary UTF-8 file
    # and invoke it by path instead; never include account credentials in output.
    $mt5CheckPath = Join-Path ([System.IO.Path]::GetTempPath()) ("kitt-mt5-check-" + [guid]::NewGuid().ToString("N") + ".py")
    try {
        Set-Content -LiteralPath $mt5CheckPath -Value $mt5Check -Encoding UTF8
        $mt5Output = & $python $mt5CheckPath 2>&1
        $mt5ExitCode = $LASTEXITCODE
    } finally {
        Remove-Item -LiteralPath $mt5CheckPath -Force -ErrorAction SilentlyContinue
    }
    if ($mt5ExitCode -ne 0 -or ($mt5Output -join " ") -notmatch "MT5_CONNECTED") { throw "KITT Python cannot read the active MT5 terminal. Confirm MT5 is logged in and install bridge_agent\python\requirements.txt. Details: $($mt5Output -join ' ')" }
    Write-Host ($mt5Output -join " ")
}
# Use the intentionally public liveness endpoint; runtime diagnostics require an authenticated dashboard session.
$apiUrl = "http://127.0.0.1:$ApiPort/status"
$apiListener = Get-ListeningProcess -Port $ApiPort
if ($apiListener) {
    try {
        $health = Invoke-RestMethod -Uri $apiUrl -TimeoutSec 5
        if ($health.system -ne "KITT") { throw "A different service owns port $ApiPort." }
        Write-Host "KITT API already running; reusing it (PID $($apiListener.ProcessId))."
    } catch { throw "Port $ApiPort is occupied by a process that did not identify itself as KITT. No process was stopped. $($_.Exception.Message)" }
} else {
    $apiOut = Join-Path $logDir "api.stdout.log"; $apiErr = Join-Path $logDir "api.stderr.log"
    $apiCommand = "& '$python' -m uvicorn app.main:app --host 127.0.0.1 --port $ApiPort"
    Start-Process -FilePath "powershell.exe" -ArgumentList @("-NoProfile","-ExecutionPolicy","Bypass","-Command",$apiCommand) -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $apiOut -RedirectStandardError $apiErr | Out-Null
    $null = Wait-HttpReady -Url $apiUrl -Seconds 45 -Component "KITT API"
    Write-Host "KITT API started on loopback port $ApiPort."
}
$signerListener = Get-ListeningProcess -Port $SignerPort
if ($signerListener) {
    if ([string]$signerListener.CommandLine -notmatch [regex]::Escape("kitt_local_signer.py")) { throw "Port $SignerPort is occupied by an unknown process. No process was stopped." }
    Write-Host "KITT local signer already running; reusing it (PID $($signerListener.ProcessId))."
} else {
    $signerOut = Join-Path $logDir "signer.stdout.log"; $signerErr = Join-Path $logDir "signer.stderr.log"
    $signerCommand = "& '$python' '$signer'"
    Start-Process -FilePath "powershell.exe" -ArgumentList @("-NoProfile","-ExecutionPolicy","Bypass","-Command",$signerCommand) -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $signerOut -RedirectStandardError $signerErr | Out-Null
    $deadline = (Get-Date).AddSeconds(30)
    do { Start-Sleep -Milliseconds 500; $signerListener = Get-ListeningProcess -Port $SignerPort } while (-not $signerListener -and (Get-Date) -lt $deadline)
    if (-not $signerListener -or [string]$signerListener.CommandLine -notmatch [regex]::Escape("kitt_local_signer.py")) { throw "KITT local signer did not bind to port $SignerPort. Inspect $signerErr and confirm the secret is configured in .env (do not share it)." }
    Write-Host "KITT local signer started on loopback port $SignerPort."
}
Write-Host ""
Write-Host "KITT local services are ready."
Write-Host "API:    $apiUrl"
Write-Host "Signer: http://127.0.0.1:$SignerPort (loopback only)"
Write-Host "Logs:   $logDir"
Write-Host "Broker order execution remains disabled by the EA default switches."
Write-Host "Attach the KITT EA to one EURUSD or XAUUSD chart once, then save that MT5 chart profile/template for restoration after restart."
