<#
.SYNOPSIS
  Run photo-dedup on any folder without typing Docker commands.

.EXAMPLE
  .\photo-dedup.ps1 auto  "D:\Photos\birthday"      # index, pick best shots, write report
  .\photo-dedup.ps1 apply "D:\Photos\birthday" --confirm
  .\photo-dedup.ps1 fix   "D:\Photos\birthday"
  .\photo-dedup.ps1 clean "D:\Photos\birthday" --cache --confirm
  .\photo-dedup.ps1 build                            # rebuild the image after code changes
#>
# Not 'Stop': Windows PowerShell 5.1 turns anything a native command prints to
# stderr into a script-ending error. Failures are checked via exit codes instead.
$ErrorActionPreference = 'Continue'
$image = if ($env:PHOTODEDUP_IMAGE) { $env:PHOTODEDUP_IMAGE } else { 'photo-dedup:latest' }

function Fail([string]$message) { Write-Host "error: $message" -ForegroundColor Red; exit 1 }

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Fail "Docker is not installed (docker not found on PATH)." }
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$command = if ($args.Count -ge 1) { [string]$args[0] } else { '--help' }

if ($command -eq 'build') {
    docker build -t $image $here
    exit $LASTEXITCODE
}
# `docker images -q` prints the image id, or nothing (and no error) if it's missing.
$found = docker images -q $image
if ($LASTEXITCODE -ne 0) { Fail "Docker is not responding. Start Docker Desktop and try again." }
if (-not $found) {
    Write-Host "Building the photo-dedup image (first run only, takes a few minutes)..."
    docker build -t $image $here
    if ($LASTEXITCODE -ne 0) { Fail "the image build failed (see the output above)." }
}

# Commands that take no folder.
if ($command -in @('doctor', '--help', '-h', '--version')) {
    docker run --rm $image $command
    exit $LASTEXITCODE
}
if ($args.Count -lt 2) {
    Fail "usage: photo-dedup.ps1 <command> <folder> [options]   (photo-dedup.ps1 --help lists commands)"
}
if (-not (Test-Path -LiteralPath ([string]$args[1]) -PathType Container)) { Fail "not a folder: $($args[1])" }
$folder = (Resolve-Path -LiteralPath ([string]$args[1])).Path
$rest = @(); if ($args.Count -gt 2) { $rest = $args[2..($args.Count - 1)] }

# -t gives live progress bars when run from a terminal. --rm removes the
# container afterwards, so nothing is left behind outside the photo folder.
$tty = @(); if (-not [Console]::IsOutputRedirected) { $tty = @('-t') }
docker run --rm @tty -v "${folder}:/media" $image $command /media @rest
$code = $LASTEXITCODE

if ($code -eq 0 -and $command -in @('auto', 'report')) {
    Write-Host "`nReport: $(Join-Path $folder '.photo-dedup\report.html')"
}
exit $code
