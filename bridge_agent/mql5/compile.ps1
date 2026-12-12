[CmdletBinding()]
param(
    [string]$MetaEditorPath = "",
    [string]$LogPath = (Join-Path $env:TEMP "KITT_Telemetry_Bridge.compile.log")
)

$ErrorActionPreference = "Stop"
$sourcePath = Join-Path $PSScriptRoot "KITT_Telemetry_Bridge.mq5"

if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
    throw "MQL5 source file was not found: $sourcePath"
}

if ([string]::IsNullOrWhiteSpace($MetaEditorPath)) {
    $programFilesX86 = [Environment]::GetFolderPath("ProgramFilesX86")
    $candidates = @(
        (Join-Path $env:ProgramFiles "MetaTrader 5\metaeditor64.exe"),
        (Join-Path $programFilesX86 "MetaTrader 5\metaeditor64.exe")
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) }

    if (-not $candidates) {
        $command = Get-Command "metaeditor64.exe" -ErrorAction SilentlyContinue
        if ($command) {
            $candidates = @($command.Source)
        }
    }

    if (-not $candidates -and $env:APPDATA) {
        $terminalRoot = Join-Path $env:APPDATA "MetaQuotes\Terminal"
        if (Test-Path -LiteralPath $terminalRoot) {
            $candidates = @(
                Get-ChildItem -Path $terminalRoot -Filter "metaeditor64.exe" -File -Recurse -ErrorAction SilentlyContinue |
                    Select-Object -ExpandProperty FullName
            )
        }
    }

    if (-not $candidates) {
        throw "MetaEditor was not found. Supply -MetaEditorPath with the full path to metaeditor64.exe."
    }
    # Force array semantics: a single candidate must remain a full path, not its first character.
    $MetaEditorPath = [string](@($candidates)[0])
}

if (-not (Test-Path -LiteralPath $MetaEditorPath -PathType Leaf)) {
    throw "MetaEditor executable was not found: $MetaEditorPath"
}

$resolvedEditor = (Resolve-Path -LiteralPath $MetaEditorPath).Path
$resolvedSource = (Resolve-Path -LiteralPath $sourcePath).Path
$resolvedLog = [System.IO.Path]::GetFullPath($LogPath)

if (Test-Path -LiteralPath $resolvedLog) {
    Remove-Item -LiteralPath $resolvedLog -Force
}

$arguments = @(
    "/compile:`"$resolvedSource`"",
    "/log:`"$resolvedLog`""
)

Write-Host "Compiling KITT telemetry bridge with MetaEditor..."
Write-Host "Source: $resolvedSource"
Write-Host "Log:    $resolvedLog"

$compiledPath = [System.IO.Path]::ChangeExtension($resolvedSource, ".ex5")

# A previous build must not make a failed compile look successful.
if (Test-Path -LiteralPath $compiledPath -PathType Leaf) {
    Remove-Item -LiteralPath $compiledPath -Force
}

$process = Start-Process -FilePath $resolvedEditor -ArgumentList $arguments -Wait -PassThru

# MetaEditor may return a non-zero process code even when its own log reports
# successful code generation. The compiler result and fresh EX5 artifact are
# authoritative; do not reject a verified build on process exit code alone.
if (-not (Test-Path -LiteralPath $resolvedLog -PathType Leaf)) {
    throw "MetaEditor did not produce a compile log (process exit code $($process.ExitCode)). Check the MetaEditor installation and command-line options."
}

$log = Get-Content -LiteralPath $resolvedLog -Raw
if ($log -notmatch '(?i)Result:\s*0 errors,\s*\d+ warnings') {
    Write-Host $log
    throw "MQL5 compilation did not report zero errors. Do not attach this EA."
}

if (-not (Test-Path -LiteralPath $compiledPath -PathType Leaf)) {
    throw "The compiler reported zero errors but the expected EX5 output was not found: $compiledPath"
}

if ($process.ExitCode -ne 0) {
    Write-Warning "MetaEditor returned process exit code $($process.ExitCode), but its compile log reports zero errors and the fresh EX5 artifact exists."
}

Write-Host "MQL5 compilation succeeded with zero errors."
Write-Host "Warnings are shown in the compile log, if any."
Write-Host "Compiled file: $compiledPath"
Write-Host "Compile log:   $resolvedLog"
